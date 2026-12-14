"""实验录制器（P6/G5）。

核心纪律（G5 验收项）：
1. **未授权不落盘**：``research_mode=False`` 或 ``recording_authorized=False`` 时
   **不创建任何音视频文件**，只在内存里计数并给出明确状态；
   事件流（JSONL）允许记录（它是元数据/算法日志，不含原始人声波形），
   但其 manifest 会标注未授权。
2. **原始文件只读**：录制完成后 ``finalize()`` 计算 SHA-256 并写入 manifest；
   之后任何写入都会被检测（``verify_files``）。
3. **删不掉就报告**：``finalize`` 失败时异常向上抛，不静默吞掉。

目录结构：``experiments/<experiment_id>/``

    manifest.json          实验元数据（含所有文件 SHA-256）
    events.jsonl           事件流（可重放的统一事件序列）
    audio.wav              多通道音频（**仅授权 + 科研模式**）
    imu.csv                IMU 采样（**仅授权 + 科研模式**）
    video.mp4              可选视频（**仅授权 + 科研模式**）
    evaluation.json        DOA 评测结果（若有真值）
    report.md              自动生成的报告
"""

from __future__ import annotations

import json
import shutil
import subprocess
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from echomeet.core.errors import DeviceError
from echomeet.core.events import EventEnvelope
from echomeet.experiments.manifest import (
    ExperimentManifest,
    FileEntry,
    GroundTruthInfo,
    new_manifest,
    sha256_file,
    utc_now_iso,
)
from echomeet.sources.replay import write_recording


def _git_commit(project_root: Path) -> str:
    """读取当前 git commit；不在仓库内则返回空字符串（如实留空）。"""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


@dataclass
class RecordingState:
    """录制状态（暴露给 UI，让用户明确知道当前是否在采集）。"""

    experiment_id: str
    research_mode: bool
    recording_authorized: bool
    events_captured: int = 0
    audio_blocks: int = 0
    imu_rows: int = 0
    audio_persisted: bool = False
    imu_persisted: bool = False
    started_utc: str = field(default_factory=utc_now_iso)
    last_error: str = ""

    @property
    def raw_persistence_allowed(self) -> bool:
        return self.research_mode and self.recording_authorized

    def describe(self) -> str:
        if self.raw_persistence_allowed:
            mode = "科研模式 + 已授权：原始音视频会落盘"
        else:
            reasons = []
            if not self.research_mode:
                reasons.append("未开启科研模式")
            if not self.recording_authorized:
                reasons.append("未获得录制授权")
            mode = f"**不持久化原始音视频**（{ '、'.join(reasons) }）"
        return (
            f"实验 {self.experiment_id}：{mode}；"
            f"已记录事件 {self.events_captured} 条、音频块 {self.audio_blocks}、"
            f"IMU 采样 {self.imu_rows}"
            + (f"；最后错误：{self.last_error}" if self.last_error else "")
        )


class ExperimentRecorder:
    """一次实验的录制会话。

    使用方式::

        recorder = ExperimentRecorder(root, session_id, source_mode,
                                      research_mode=True, recording_authorized=True)
        recorder.start()
        recorder.record_event(envelope)
        recorder.add_audio_block(samples)   # 未授权时只计数，不写文件
        recorder.add_imu_sample(t_ns, r, p, y)
        manifest = recorder.finalize()      # 算哈希、写 manifest
    """

    def __init__(
        self,
        experiments_root: Path | str,
        session_id: str,
        source_mode: str,
        *,
        experiment_id: str | None = None,
        research_mode: bool = False,
        recording_authorized: bool = False,
        sample_rate_hz: int = 16000,
        calibrations: dict[str, str] | None = None,
        device_firmware: dict[str, str] | None = None,
        parameters: dict[str, object] | None = None,
        ground_truth: GroundTruthInfo | None = None,
        project_root: Path | str | None = None,
    ) -> None:
        self._root = Path(experiments_root)
        self._experiment_id = experiment_id or datetime.now(
            timezone.utc
        ).strftime("exp-%Y%m%d-%H%M%S-%f")
        if not re.fullmatch(r"[\w-]{1,120}", self._experiment_id) or self._experiment_id in (".",".."):
            raise ValueError("实验 ID 只能包含文字、数字、下划线或短横线")
        self._dir = self._root / self._experiment_id
        self._session_id = session_id
        self._source_mode = source_mode
        self._sample_rate_hz = sample_rate_hz
        self._calibrations = dict(calibrations or {})
        self._device_firmware = dict(device_firmware or {})
        self._parameters = dict(parameters or {})
        self._ground_truth = ground_truth or GroundTruthInfo()
        self._project_root = Path(project_root) if project_root else Path.cwd()

        self._state = RecordingState(
            experiment_id=self._experiment_id,
            research_mode=research_mode,
            recording_authorized=recording_authorized,
        )
        self._events: list[EventEnvelope] = []
        self._audio_chunks: list[np.ndarray] = []
        self._imu_rows: list[tuple[int, float, float, float]] = []
        self._finalized = False
        self._first_event_ns: int | None = None
        self._last_event_ns: int | None = None
        self._audio_index: list[dict] = []
        self._audio_sample_offset = 0
        self._audio_writer = None
        self._audio_channels = None
        self._imu_writer = None
        self._camera_index=[]
        self._camera_files=[]

    # ---- 属性 ----

    @property
    def state(self) -> RecordingState:
        return self._state

    @property
    def experiment_id(self) -> str:
        return self._experiment_id

    @property
    def directory(self) -> Path:
        return self._dir

    @property
    def is_finalized(self) -> bool:
        return self._finalized

    # ---- 生命周期 ----

    def start(self) -> Path:
        """创建实验目录。**未授权时也会创建目录**（事件流仍需记录），
        但不会写任何音视频文件。"""
        self._dir.mkdir(parents=True, exist_ok=False)
        return self._dir

    # ---- 数据写入 ----

    def record_event(self, envelope: EventEnvelope) -> None:
        if self._finalized:
            raise DeviceError("实验已结束（finalize 后不可再写入）")
        self._events.append(envelope)
        self._state.events_captured += 1
        if self._first_event_ns is None:
            self._first_event_ns = envelope.monotonic_ns
        self._last_event_ns = envelope.monotonic_ns

    def add_audio_block(self, samples: np.ndarray) -> bool:
        """加入一块多通道音频。

        返回是否**真的会落盘**。未授权时只计数并返回 False ——
        绝不偷偷写文件。
        """
        if self._finalized:
            raise DeviceError("实验已结束（finalize 后不可再写入）")
        self._state.audio_blocks += 1
        if not self._state.raw_persistence_allowed:
            return False
        array = np.asarray(samples)
        if array.ndim == 1:
            array = array.reshape(-1, 1)
        if self._audio_channels is not None and array.shape[1] != self._audio_channels:
            raise DeviceError("实验中音频通道数发生变化，拒绝混写")
        if self._audio_writer is None:
            import wave
            self._audio_channels=array.shape[1]
            self._audio_writer=wave.open(str(self._dir/'audio.wav'),'wb')
            self._audio_writer.setnchannels(self._audio_channels)
            self._audio_writer.setsampwidth(2)
            self._audio_writer.setframerate(self._sample_rate_hz)
        self._audio_writer.writeframes(np.ascontiguousarray(array,dtype='<i2').tobytes())
        return True

    def record_audio_event(self, envelope: EventEnvelope, samples: np.ndarray) -> None:
        payload = envelope.payload
        if payload.sample_rate_hz != self._sample_rate_hz:
            raise DeviceError("录制采样率与音频事件不一致")
        if self.add_audio_block(samples):
            self._audio_index.append({"event_id": envelope.event_id,
                "offset": self._audio_sample_offset, "count": payload.sample_count})
            self._audio_sample_offset += payload.sample_count

    def add_imu_sample(
        self, mono_ns: int, roll_deg: float, pitch_deg: float, yaw_deg: float
    ) -> bool:
        """加入一条 IMU 采样。未授权时只计数并返回 False。"""
        if self._finalized:
            raise DeviceError("实验已结束（finalize 后不可再写入）")
        self._state.imu_rows += 1
        if not self._state.raw_persistence_allowed:
            return False
        if self._imu_writer is None:
            self._imu_writer=(self._dir/'imu.csv').open('x',encoding='utf-8')
            self._imu_writer.write('monotonic_ns,roll_deg,pitch_deg,yaw_deg\n')
        self._imu_writer.write(f'{int(mono_ns)},{roll_deg:.4f},{pitch_deg:.4f},{yaw_deg:.4f}\n')
        return True

    # ---- 结束 ----

    def record_camera_event(self, envelope, frame) -> None:
        if self._finalized: raise DeviceError('实验已结束')
        if not self._state.raw_persistence_allowed:return
        import cv2
        directory=self._dir/'raw'/'camera';directory.mkdir(parents=True,exist_ok=True)
        path=directory/f'{len(self._camera_index):08d}.png'
        if not cv2.imwrite(str(path),np.asarray(frame)):
            raise DeviceError('相机帧写盘失败')
        self._camera_index.append({'event_id':envelope.event_id,'path':path.relative_to(self._dir).as_posix()})
        self._camera_files.append(path)

    def finalize(self, extra_files: list[tuple[str, str]] | None = None) -> ExperimentManifest:
        """写盘、计算 SHA-256、生成 manifest。

        ``extra_files`` 用于登记外部已写入的文件（如 evaluation.json）：
        ``[(相对路径, kind), ...]``。
        """
        if self._finalized:
            raise DeviceError("实验已 finalize，重复调用被拒绝")
        self._dir.mkdir(parents=True, exist_ok=True)

        files: list[FileEntry] = []

        # 1) 事件流（无论是否授权都记录：它是元数据/算法日志）
        events_path = self._dir / "events.jsonl"
        self._events.sort(key=lambda e: e.monotonic_ns)
        write_recording(events_path, self._events)
        files.append(self._entry(events_path, "events"))

        # 2) 音频（仅授权 + 科研模式）
        if self._audio_writer is not None:
            self._audio_writer.close(); self._audio_writer=None
            audio_path = self._dir / "audio.wav"
            files.append(self._entry(audio_path, "audio"))
            self._state.audio_persisted = True
            if self._audio_index:
                index_path = self._dir / "audio_index.json"
                index_path.write_text(json.dumps(self._audio_index), encoding="utf-8")
                files.append(self._entry(index_path, "audio_index"))

        # 3) IMU CSV（仅授权 + 科研模式）
        if self._imu_writer is not None:
            self._imu_writer.close();self._imu_writer=None
            imu_path = self._dir / "imu.csv"
            files.append(self._entry(imu_path, "imu_csv"))
            self._state.imu_persisted = True

        # 4) 外部登记的文件
        if self._camera_index:
            index_path=self._dir/'camera_index.json'
            index_path.write_text(json.dumps(self._camera_index),encoding='utf-8')
            files.append(self._entry(index_path,'camera_index'))
            files.extend(self._entry(path,'camera_frame') for path in self._camera_files)
        for rel_path, kind in extra_files or []:
            path = self._dir / rel_path
            if path.exists():
                files.append(self._entry(path, kind))

        duration_ms = 0
        if self._first_event_ns is not None and self._last_event_ns is not None:
            duration_ms = int((self._last_event_ns - self._first_event_ns) / 1_000_000)

        manifest = new_manifest(
            experiment_id=self._experiment_id,
            session_id=self._session_id,
            source_mode=self._source_mode,
            git_commit=_git_commit(self._project_root),
            calibrations=self._calibrations,
            device_firmware=self._device_firmware,
            parameters=self._parameters,
            recording_authorized=self._state.recording_authorized,
            research_mode=self._state.research_mode,
            ground_truth=self._ground_truth,
        )
        manifest.event_count = len(self._events)
        manifest.duration_ms = duration_ms
        manifest.files = files

        # manifest 自身不参与哈希表（否则自指）
        manifest_path = manifest.save(self._dir / "manifest.json")
        self._finalized = True
        return manifest

    def _entry(self, path: Path, kind: str) -> FileEntry:
        return FileEntry(
            path=path.relative_to(self._dir).as_posix(),
            sha256=sha256_file(path),
            bytes=path.stat().st_size,
            kind=kind,
        )

    def _write_wav(self, path: Path, chunks: list[np.ndarray]) -> None:
        """写 16-bit PCM 多通道 WAV。"""
        import wave

        channels = max(c.shape[1] for c in chunks)
        data = np.concatenate([self._pad_channels(c, channels) for c in chunks], axis=0)
        pcm = np.ascontiguousarray(data.astype(np.int16))
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(2)
            handle.setframerate(self._sample_rate_hz)
            handle.writeframes(pcm.tobytes())

    @staticmethod
    def _pad_channels(block: np.ndarray, channels: int) -> np.ndarray:
        if block.shape[1] == channels:
            return block
        out = np.zeros((block.shape[0], channels), dtype=block.dtype)
        out[:, : block.shape[1]] = block
        return out

    def _write_imu_csv(self, path: Path) -> None:
        lines = ["monotonic_ns,roll_deg,pitch_deg,yaw_deg"]
        for mono_ns, roll, pitch, yaw in self._imu_rows:
            lines.append(f"{mono_ns},{roll:.4f},{pitch:.4f},{yaw:.4f}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---- 清理 ----

    def discard(self) -> None:
        """放弃本次实验（删除目录）。用于用户取消。"""
        if self._audio_writer is not None:
            self._audio_writer.close();self._audio_writer=None
        if self._imu_writer is not None:
            self._imu_writer.close();self._imu_writer=None
        if self._dir.exists():
            shutil.rmtree(self._dir, ignore_errors=False)
        self._finalized = True
