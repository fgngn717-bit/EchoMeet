"""实验服务（P6/G5）：把录制器、索引、manifest 和回放调度组装到一起。

UI 与 CLI 都通过这一层操作实验，避免各自拼装路径与状态。

设计要点：
- **授权门控在服务层统一判定**：UI 只能传"用户勾选了授权/科研模式"，
  是否真的落盘由 :class:`~echomeet.experiments.recorder.ExperimentRecorder` 决定；
- **事件订阅可选**：``start_experiment(subscribe_bus=True)`` 会把录制器挂到
  事件总线上自动记录事件；测试或离线分析时可关闭；
- **目录结构遵守 EXPERIMENT_SUBDIRS**：raw/derived/labels/reports 分离，
  录制器写 raw（原始音视频），评测写 derived。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
import json
import wave
import zipfile
from dataclasses import replace
import numpy as np

from echomeet.core.events import EventEnvelope, EventType
from echomeet.core.session import SessionManager
from echomeet.experiments.evaluation import (
    DoaEvaluation,
    evaluate_doa,
    format_evaluation_report,
    write_evaluation_csv,
)
from echomeet.experiments.index_db import ExperimentIndex, IndexEntry
from echomeet.experiments.manifest import ExperimentManifest, GroundTruthInfo
from echomeet.experiments.recorder import ExperimentRecorder
from echomeet.sources.bus import EventBus
from echomeet.sources.replay_scheduler import ReplayScheduler
from echomeet.sources.buffers import BufferRegistry


@dataclass
class ExperimentPaths:
    """单个实验的标准子目录路径集合。"""

    root: Path

    @property
    def raw(self) -> Path:
        return self.root / "raw"

    @property
    def derived(self) -> Path:
        return self.root / "derived"

    @property
    def labels(self) -> Path:
        return self.root / "labels"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    def ensure(self) -> "ExperimentPaths":
        for path in (self.root, self.raw, self.derived, self.labels, self.reports):
            path.mkdir(parents=True, exist_ok=True)
        return self


def _rel_posix(root: Path, path: Path) -> str:
    """相对路径统一为 POSIX 风格（跨平台一致的 manifest 键）。"""
    return path.relative_to(root).as_posix()


class ExperimentService:
    """实验生命周期服务。"""

    def __init__(
        self,
        experiments_root: Path | str,
        sessions: SessionManager,
        bus: EventBus,
        *,
        project_root: Path | str | None = None,
        buffers: BufferRegistry | None = None,
        accounts=None,
        metadata_provider=None,
    ) -> None:
        self._root = Path(experiments_root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._sessions = sessions
        self._bus = bus
        self._project_root = Path(project_root) if project_root else Path.cwd()
        self._index = ExperimentIndex(self._root / "index.db")
        self._recorder: ExperimentRecorder | None = None
        self._unsubscribe = None
        self._scheduler: ReplayScheduler | None = None
        self._buffers = buffers
        self._record_lock = threading.RLock()
        self.accounts = accounts
        self._metadata_provider=metadata_provider
        self._record_video=False
        self._recording_username=None

    # ---- 属性 ----

    @property
    def root(self) -> Path:
        return self._root

    @property
    def index(self) -> ExperimentIndex:
        return self._index

    @property
    def active_recorder(self) -> ExperimentRecorder | None:
        return self._recorder

    @property
    def scheduler(self) -> ReplayScheduler | None:
        return self._scheduler

    @property
    def is_recording(self) -> bool:
        return self._recorder is not None

    # ---- 录制 ----

    def start_experiment(
        self,
        *,
        experiment_id: str | None = None,
        research_mode: bool = False,
        recording_authorized: bool = False,
        sample_rate_hz: int | None = None,
        calibrations: dict[str, str] | None = None,
        device_firmware: dict[str, str] | None = None,
        parameters: dict[str, object] | None = None,
        ground_truth: GroundTruthInfo | None = None,
        record_video: bool = False,
    ) -> ExperimentRecorder:
        """开始一次实验录制。必须有活动会话。"""
        session = self._sessions.active
        if session is None:
            raise ValueError("开始实验前必须先启动会话")
        if self._recorder is not None:
            raise ValueError("已有实验在录制中，请先结束当前实验")
        if self.accounts is not None:
            self._recording_username=self.accounts.require_user().username
        snapshot=self._metadata_provider() if self._metadata_provider else {}
        sample_rate_hz=sample_rate_hz or snapshot.get('sample_rate_hz',16000)
        calibrations=calibrations if calibrations is not None else snapshot.get('calibrations')
        parameters=parameters if parameters is not None else snapshot.get('parameters')
        parameters=dict(parameters or {})
        parameters['record_video']=bool(record_video)
        self._record_video=bool(record_video)

        recorder = ExperimentRecorder(
            self._root,
            session_id=session.session_id,
            source_mode=session.mode.value,
            experiment_id=experiment_id,
            research_mode=research_mode,
            recording_authorized=recording_authorized,
            sample_rate_hz=sample_rate_hz,
            calibrations=calibrations,
            device_firmware=device_firmware,
            parameters=parameters,
            ground_truth=ground_truth,
            project_root=self._project_root,
        )
        recorder.start()
        if self.accounts is not None:
            self.accounts.register_experiment(recorder.experiment_id)
        ExperimentPaths(recorder.directory).ensure()

        # 自动记录事件流（订阅总线）
        self._unsubscribe = self._bus.subscribe(self._on_event)
        self._recorder = recorder
        return recorder

    def _on_event(self, envelope: EventEnvelope) -> None:
        with self._record_lock:
            recorder = self._recorder
            if recorder is None or recorder.is_finalized:
                return
            if self.accounts is not None:
                user=self.accounts.current_user()
                if user is None or user.username!=self._recording_username:
                    recorder.state.last_error='账户已变化，停止接收本次实验数据'
                    return
            recorder.record_event(envelope)
            if envelope.event_type is EventType.AUDIO_FRAME and self._buffers is not None:
                try:
                    recorder.record_audio_event(envelope, self._buffers.get(envelope.payload.buffer_id))
                except (KeyError, ValueError) as exc:
                    recorder.state.last_error = str(exc)
            elif envelope.event_type is EventType.IMU_POSE:
                p = envelope.payload
                if all(v is not None for v in (p.roll_deg,p.pitch_deg,p.yaw_deg)):
                    recorder.add_imu_sample(envelope.monotonic_ns,p.roll_deg,p.pitch_deg,p.yaw_deg)
            elif envelope.event_type is EventType.CAMERA_FRAME_REF and self._record_video and self._buffers is not None:
                try:recorder.record_camera_event(envelope,self._buffers.get(envelope.payload.buffer_id))
                except (KeyError,ValueError) as exc:recorder.state.last_error=str(exc)

    def stop_experiment(self) -> ExperimentManifest:
        """结束录制、算哈希、写 manifest、更新索引。

        若实验带真值标注，自动生成评测报告与 CSV 到 ``derived/``。
        """
        if self._recorder is None:
            raise ValueError("当前没有进行中的实验")
        recorder = self._recorder
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        with self._record_lock:
            self._recorder = None

        paths = ExperimentPaths(recorder.directory)
        extra: list[tuple[str, str]] = []

        # 有真值才做评测；未标注时评测器自身不会产出任何误差数字
        events_path = recorder.directory / "events.jsonl"
        manifest = recorder.finalize()
        evaluation = self._evaluate_from(events_path, manifest.ground_truth)
        if evaluation is not None:
            csv_path = write_evaluation_csv(
                evaluation, paths.derived / "doa_evaluation.csv"
            )
            report_path = paths.derived / "doa_evaluation.md"
            report_path.write_text(
                format_evaluation_report(evaluation), encoding="utf-8"
            )
            # manifest 内相对路径统一用 "/"（跨平台一致，且便于哈希复核）
            extra.append((_rel_posix(recorder.directory, csv_path), "evaluation"))
            extra.append((_rel_posix(recorder.directory, report_path), "report"))
            # 重新登记带派生文件的 manifest
            manifest = self._reharvest(recorder, manifest, extra)

        entry = IndexEntry.from_manifest(
            manifest, recorder.directory, recorder.directory / "manifest.json"
        )
        self._index.add(entry)
        return manifest

    def _evaluate_from(self, events_path: Path, ground_truth: GroundTruthInfo):
        """从事件文件重放评测（默认用 payload 里的 true_azimuth_deg，若有）。"""
        from echomeet.sources.replay import load_recording

        if not events_path.exists():
            return None
        try:
            envelopes = load_recording(events_path)
        except Exception:  # noqa: BLE001 - 事件文件损坏不应阻塞收尾
            return None
        return evaluate_doa(envelopes, ground_truth)

    def _reharvest(
        self,
        recorder: ExperimentRecorder,
        manifest: ExperimentManifest,
        extra: list[tuple[str, str]],
    ) -> ExperimentManifest:
        """把派生文件补进 manifest 并重算哈希（保持原始文件哈希不变）。"""
        from echomeet.experiments.manifest import FileEntry, sha256_file

        existing = {f.path for f in manifest.files}
        for rel_path, kind in extra:
            path = recorder.directory / rel_path
            if not path.exists() or rel_path in existing:
                continue
            manifest.files.append(
                FileEntry(
                    path=rel_path,
                    sha256=sha256_file(path),
                    bytes=path.stat().st_size,
                    kind=kind,
                )
            )
        manifest.save(recorder.directory / "manifest.json")
        return manifest

    # ---- 回放 ----

    def open_replay(self, experiment_id_or_path: str | Path) -> ReplayScheduler:
        """打开某实验（或直接给事件文件路径）的同步回放调度器。"""
        path = self._resolve_events_path(experiment_id_or_path)
        if self.accounts is not None:
            self.accounts.require_access(path.parent.name,raw=True)
        if not path.exists():
            raise FileNotFoundError(f"找不到可回放的事件文件：{path}")
        manifest_path = path.parent / "manifest.json"
        if manifest_path.exists():
            problems = ExperimentManifest.load(manifest_path).verify_files(path.parent)
            if problems:
                raise ValueError("实验完整性异常：" + "；".join(problems))
        index_path = path.parent / "audio_index.json"
        audio_index = {row["event_id"]: row for row in json.loads(index_path.read_text(encoding="utf-8"))} if index_path.exists() else {}
        camera_path=path.parent/'camera_index.json'
        camera_index={row['event_id']:row for row in json.loads(camera_path.read_text(encoding='utf-8'))} if camera_path.exists() else {}
        def prepare(event):
            if self.accounts is not None:
                self.accounts.require_access(path.parent.name,raw=True)
            if event.event_type is EventType.CAMERA_FRAME_REF and event.event_id in camera_index and self._buffers is not None:
                import cv2
                frame_path=(path.parent/camera_index[event.event_id]['path']).resolve()
                if not frame_path.is_relative_to(path.parent.resolve()):raise ValueError('相机帧路径越界')
                frame=cv2.imread(str(frame_path))
                if frame is None:raise ValueError('相机帧无法解码')
                return replace(event,payload=replace(event.payload,buffer_id=self._buffers.put(frame)))
            if event.event_type is not EventType.AUDIO_FRAME or event.event_id not in audio_index or self._buffers is None:
                return event
            row = audio_index[event.event_id]
            with wave.open(str(path.parent / "audio.wav"), "rb") as handle:
                handle.setpos(row["offset"])
                data = np.frombuffer(handle.readframes(row["count"]), dtype="<i2").reshape(-1, handle.getnchannels()).copy()
            return replace(event, payload=replace(event.payload, buffer_id=self._buffers.put(data)))
        self._scheduler = ReplayScheduler(path, prepare_event=prepare)
        return self._scheduler

    def _resolve_events_path(self, target: str | Path) -> Path:
        candidate = Path(target)
        if self.accounts is not None:
            resolved=(candidate if candidate.is_absolute() else self._root/candidate).resolve()
            if not resolved.is_relative_to(self._root.resolve()):
                raise ValueError("实验路径必须位于当前实验根目录")
            candidate=resolved
        if candidate.is_file():
            return candidate
        if candidate.is_dir():
            return candidate / "events.jsonl"
        # 当作 experiment_id
        return self._root / str(target) / "events.jsonl"

    # ---- 查询 ----

    def list_experiments(self) -> list[IndexEntry]:
        entries = self._index.list()
        return entries if self.accounts is None else [e for e in entries if self.accounts.can_access(e.experiment_id)]

    def load_manifest(self, experiment_id: str) -> ExperimentManifest | None:
        if self.accounts is not None:
            self.accounts.require_access(experiment_id)
        path = self._experiment_directory(experiment_id) / "manifest.json"
        if not path.exists():
            return None
        return ExperimentManifest.load(path)

    def verify(self, experiment_id: str) -> list[str]:
        """复查某实验全部文件哈希。空列表 = 完好。"""
        manifest = self.load_manifest(experiment_id)
        if manifest is None:
            return [f"找不到实验 {experiment_id}"]
        return manifest.verify_files(self._root / experiment_id)

    def _experiment_directory(self, experiment_id: str) -> Path:
        if not experiment_id or Path(experiment_id).name != experiment_id or experiment_id in ('.','..'):
            raise ValueError('无效实验 ID')
        path=(self._root/experiment_id).resolve()
        if not path.is_relative_to(self._root.resolve()):
            raise ValueError('实验目录越界')
        return path

    def read_report(self, experiment_id: str) -> str:
        if self.accounts is not None: self.accounts.require_access(experiment_id)
        path=self._experiment_directory(experiment_id)/'derived'/'doa_evaluation.md'
        return path.read_text(encoding='utf-8') if path.exists() else '此实验没有评测报告；未标注真值时不提供精度结论。'

    def export_experiment(self, experiment_id: str, destination: Path | str) -> Path:
        if self.accounts is not None: self.accounts.require_access(experiment_id,raw=True)
        manifest=self.load_manifest(experiment_id)
        if manifest is None: raise FileNotFoundError('找不到实验')
        root=self._experiment_directory(experiment_id)
        problems=manifest.verify_files(root)
        if problems: raise ValueError('文件完整性异常：'+'；'.join(problems))
        destination=Path(destination)
        with zipfile.ZipFile(destination,'x',compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(root/'manifest.json','manifest.json')
            for entry in manifest.files:
                path=(root/entry.path).resolve()
                if not path.is_relative_to(root): raise ValueError('归档路径越界')
                archive.write(path,entry.path)
        return destination


def evaluate_experiment(
    experiment_dir: Path | str,
    ground_truth: GroundTruthInfo,
    *,
    true_azimuth_lookup: dict[str, float] | None = None,
) -> DoaEvaluation:
    """离线评测一个已完成的实验目录（不启动 Qt、不需要服务实例）。"""
    from echomeet.sources.replay import load_recording

    events_path = Path(experiment_dir) / "events.jsonl"
    envelopes = load_recording(events_path) if events_path.exists() else []
    return evaluate_doa(
        envelopes, ground_truth, true_azimuth_lookup=true_azimuth_lookup
    )
