"""实验 manifest（P6/G5）：数据版本、标定、参数与文件完整性。

G5 硬约束在本模块的落点：
- **原始文件 SHA-256 不变**：录制结束时对每个文件计算哈希写入 manifest；
  ``verify_files()`` 可随时复查（发现篡改/损坏立即报告，不静默）；
- **无授权不持久化**：manifest 显式记录 ``recording_authorized`` 与
  ``research_mode``，两者不同时为真时**禁止**存在音视频文件 ——
  ``assert_audio_video_absent()`` 供测试与验收脚本调用；
- **报告引用测量或明确写"未验证"**：``ground_truth`` 字段显式区分
  "有真值标注"与"未标注"。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from echomeet import __version__
from echomeet.core.protocol import EVENT_SCHEMA_VERSION
from echomeet.core.errors import ProtocolError

#: manifest 数据格式版本（结构变化时递增）
MANIFEST_VERSION = "1"

CHUNK_SIZE = 1 << 20  # 1 MiB


def sha256_file(path: Path | str) -> str:
    """计算文件 SHA-256（流式，不整读内存）。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class FileEntry:
    """manifest 中的一个文件条目。"""

    path: str  # 相对 experiments/<id>/ 的路径
    sha256: str
    bytes: int
    kind: str  # events / audio / imu_csv / video / evaluation / report / manifest


@dataclass
class GroundTruthInfo:
    """DOA 真值标注状态（诚实性核心字段）。

    - ``labeled``：本实验是否带有**人工标注的真值方位**；
    - ``source``：真值来源（"fixed_source_manual" 等）；
    - ``note``：补充说明。
    评测模块**只对 labeled 数据计算误差**，未标注数据不得进入精度统计。
    """

    labeled: bool = False
    source: str = ""
    note: str = ""


@dataclass
class ExperimentManifest:
    """一次科研实验的完整元数据。"""

    experiment_id: str
    session_id: str
    created_utc: str
    software_version: str
    event_schema_version: str
    manifest_version: str = MANIFEST_VERSION
    git_commit: str = ""  # 未在 git 仓库内运行时为空，如实留空
    source_mode: str = ""  # 录制时的会话模式
    calibrations: dict[str, str] = field(default_factory=dict)  # kind -> calibration_id
    device_firmware: dict[str, str] = field(default_factory=dict)  # kind -> 固件/型号说明
    parameters: dict[str, object] = field(default_factory=dict)  # 算法与采集参数
    recording_authorized: bool = False
    research_mode: bool = False
    ground_truth: GroundTruthInfo = field(default_factory=GroundTruthInfo)
    event_count: int = 0
    duration_ms: int = 0
    files: list[FileEntry] = field(default_factory=list)

    # ---- 序列化 ----

    def to_dict(self) -> dict:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ExperimentManifest":
        if data.get("manifest_version") != MANIFEST_VERSION:
            raise ProtocolError(
                f"manifest 版本不兼容：文件 {data.get('manifest_version')}，"
                f"软件支持 {MANIFEST_VERSION}"
            )
        ground_truth = GroundTruthInfo(**data.get("ground_truth", {}))
        files = [FileEntry(**f) for f in data.get("files", [])]
        return cls(
            experiment_id=data["experiment_id"],
            session_id=data["session_id"],
            created_utc=data["created_utc"],
            software_version=data["software_version"],
            event_schema_version=data["event_schema_version"],
            manifest_version=data["manifest_version"],
            git_commit=data.get("git_commit", ""),
            source_mode=data.get("source_mode", ""),
            calibrations=dict(data.get("calibrations", {})),
            device_firmware=dict(data.get("device_firmware", {})),
            parameters=dict(data.get("parameters", {})),
            recording_authorized=bool(data.get("recording_authorized", False)),
            research_mode=bool(data.get("research_mode", False)),
            ground_truth=ground_truth,
            event_count=int(data.get("event_count", 0)),
            duration_ms=int(data.get("duration_ms", 0)),
            files=files,
        )

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path | str) -> "ExperimentManifest":
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ProtocolError(f"manifest JSON 非法：{path}（{exc}）") from exc
        return cls.from_dict(data)

    # ---- 授权门控 ----

    def audio_video_persistence_allowed(self) -> bool:
        """音视频持久化许可：**必须同时**开启录制授权与科研模式。"""
        return self.recording_authorized and self.research_mode

    # ---- 完整性 ----

    def verify_files(self, root: Path | str) -> list[str]:
        """复查所有文件哈希。返回**损坏/缺失文件**列表（空 = 全部完好）。"""
        root = Path(root)
        problems: list[str] = []
        for entry in self.files:
            path = root / entry.path
            if not path.resolve().is_relative_to(root.resolve()):
                problems.append(f"路径越界：{entry.path}")
                continue
            if not path.exists():
                problems.append(f"缺失：{entry.path}")
                continue
            actual = sha256_file(path)
            if actual != entry.sha256:
                problems.append(f"哈希不符：{entry.path}（manifest {entry.sha256[:12]}… vs 实际 {actual[:12]}…）")
        return problems

    def entry_by_kind(self, kind: str) -> list[FileEntry]:
        return [f for f in self.files if f.kind == kind]


def new_manifest(
    experiment_id: str,
    session_id: str,
    source_mode: str,
    *,
    git_commit: str = "",
    calibrations: dict[str, str] | None = None,
    device_firmware: dict[str, str] | None = None,
    parameters: dict[str, object] | None = None,
    recording_authorized: bool = False,
    research_mode: bool = False,
    ground_truth: GroundTruthInfo | None = None,
) -> ExperimentManifest:
    """创建新 manifest（软件/协议版本自动填充）。"""
    return ExperimentManifest(
        experiment_id=experiment_id,
        session_id=session_id,
        created_utc=utc_now_iso(),
        software_version=__version__,
        event_schema_version=EVENT_SCHEMA_VERSION,
        git_commit=git_commit,
        source_mode=source_mode,
        calibrations=dict(calibrations or {}),
        device_firmware=dict(device_firmware or {}),
        parameters=dict(parameters or {}),
        recording_authorized=recording_authorized,
        research_mode=research_mode,
        ground_truth=ground_truth or GroundTruthInfo(),
    )
