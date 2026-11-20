"""WT901C IMU 流与 WIT 协议解析接口（P3/G2 预留）。

接口合同：
- :class:`ImuStream`：打开串口持续读取，发布 ``IMU_POSE`` 事件；
  支持端口/波特率/超时配置、断线重连与串口安全释放。
- :class:`WitFrameParser`：增量字节流 -> WIT 0x55 帧（11 字节、类型、校验），
  输出 roll/pitch/yaw（度，yaw wrap 到 [-180,180)）与可用角速度；
  必须容忍多包粘连、半包、坏校验并统计异常，不得崩溃。

诚实性约束（G2 关卡）：坐标轴向/正方向/归零方式须按实机记录；
不把磁力计朝向当作绝对世界方向。实现属 P3。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from echomeet.core.errors import DeviceError
from echomeet.core.settings import ImuSettings


@dataclass(frozen=True)
class ImuSample:
    """一次解析后的姿态采样（单位约定见模块 docstring）。"""

    roll_deg: float
    pitch_deg: float
    yaw_deg: float
    gyro_dps: tuple[float, float, float] | None = None
    frame_type: int | None = None  # WIT 帧类型（如 0x53 角度包）


@dataclass(frozen=True)
class ParserStats:
    """解析健康度统计（G2 验收证据）。"""

    frames_ok: int = 0
    checksum_errors: int = 0
    partial_frames: int = 0
    bytes_consumed: int = 0


class WitFrameParser(ABC):
    """WIT 协议增量解析器接口（P3 实现）。"""

    @abstractmethod
    def feed(self, data: bytes) -> list[ImuSample]:
        """喂入任意长度字节（可能粘连/半包），返回本次完整解析出的采样。"""

    @abstractmethod
    def stats(self) -> ParserStats:
        """累计解析统计。"""

    def reset(self) -> None:
        """清空缓冲与统计（默认实现，子类按需覆盖）。"""
        raise NotImplementedError


class StubWitFrameParser(WitFrameParser):
    """占位实现：显式拒绝。"""

    def feed(self, data: bytes) -> list[ImuSample]:  # pragma: no cover
        raise DeviceError("WIT 协议解析器尚未实现（P3/G2）。")

    def stats(self) -> ParserStats:  # pragma: no cover
        raise DeviceError("WIT 协议解析器尚未实现（P3/G2）。")


class ImuStream(ABC):
    """IMU 串口流接口（P3 实现，LiveSource 的姿态后端）。"""

    @abstractmethod
    def open(self, settings: ImuSettings) -> None:
        """打开串口。物理电平/接线核对说明由实现文档提供。"""

    @abstractmethod
    def read_sample(self, timeout_s: float) -> ImuSample | None:
        """读取一个姿态采样；超时返回 None（不得抛循环异常）。"""

    @abstractmethod
    def close(self) -> None:
        """安全释放串口。"""

    @abstractmethod
    def zero_heading(self) -> None:
        """头部朝向归零校准（P3：记录归零方式，避免当作绝对方向）。"""


class StubImuStream(ImuStream):
    """占位实现：显式拒绝。"""

    def open(self, settings: ImuSettings) -> None:
        raise DeviceError(
            "IMU 串口流尚未实现（P3/G2，PENDING_HARDWARE）："
            "须接入 WT901C-TTL 并核对电平与接线后方可启用。"
        )

    def read_sample(self, timeout_s: float) -> ImuSample | None:  # pragma: no cover
        raise DeviceError("IMU 串口流未实现（P3/G2）。")

    def close(self) -> None:  # pragma: no cover
        return None

    def zero_heading(self) -> None:  # pragma: no cover
        raise DeviceError("IMU 串口流未实现（P3/G2）。")
