"""实验仓库与回放控制器接口（P6/G5 预留）。

接口合同：
- :class:`ExperimentRepository`：创建实验目录（manifest + raw/derived/labels/
  reports）、登记设备时间戳/时钟域/偏移估计与丢帧、计算文件 SHA-256；
- :class:`PlaybackController`：统一事件流回放，支持暂停/恢复/跳时间/变速；
  跳时间必须清空 HUD 过期状态（路线图 P6）。

诚实性约束（G5 关卡）：原始文件 SHA-256 不可变；无录制授权不持久化音视频；
评测必须区分"有真值"与"未标注推测"；报告自动引用实测或明确写"未验证"。
实现属 P6。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from echomeet.core.errors import EchoMeetError


class ExperimentError(EchoMeetError):
    """实验目录/manifest/授权状态非法。"""


@dataclass(frozen=True)
class ManifestInfo:
    """实验 manifest 摘要（P6 完整字段见 manifest.json schema）。"""

    experiment_id: str
    source_mode: str
    consent_recorded: bool  # 参与者授权状态，未授权不得持久化音视频
    file_hashes: dict[str, str]  # {相对路径: sha256}


class ExperimentRepository(ABC):
    """实验数据仓库接口（P6 实现）。"""

    @abstractmethod
    def create_experiment(self, source_mode: str, note: str = "") -> Path:
        """创建 experiments/<id>/ 标准目录并初始化 manifest。"""

    @abstractmethod
    def register_artifact(self, experiment_id: str, path: Path, to_raw: bool) -> str:
        """登记数据文件并计算 SHA-256；raw 文件登记后只读保护。"""

    @abstractmethod
    def record_clock_domain(
        self, experiment_id: str, device: str, domain: str, offset_estimate_ns: int | None
    ) -> None:
        """记录各设备时间戳、时钟域与偏移估计（未测得则 None，不虚报）。"""


class PlaybackController(ABC):
    """事件流回放控制接口（P6 实现；P1 的 ReplaySource 是其顺序子集）。"""

    @abstractmethod
    def play(self) -> None: ...

    @abstractmethod
    def pause(self) -> None: ...

    @abstractmethod
    def seek(self, monotonic_ns: int) -> None:
        """跳时间：清空订阅端过期 HUD 状态后从新时刻继续。"""

    @abstractmethod
    def set_speed(self, ratio: float) -> None: ...


class StubExperimentRepository(ExperimentRepository):
    """占位实现：显式拒绝。"""

    def create_experiment(self, source_mode: str, note: str = "") -> Path:  # pragma: no cover
        raise ExperimentError("实验仓库尚未实现（P6/G5）。")

    def register_artifact(self, experiment_id: str, path: Path, to_raw: bool) -> str:  # pragma: no cover
        raise ExperimentError("实验仓库尚未实现（P6/G5）。")

    def record_clock_domain(
        self, experiment_id: str, device: str, domain: str, offset_estimate_ns: int | None
    ) -> None:  # pragma: no cover
        raise ExperimentError("实验仓库尚未实现（P6/G5）。")
