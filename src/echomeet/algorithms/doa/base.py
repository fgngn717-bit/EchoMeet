"""DOA 估计器接口（P4/G3 预留）。

接口合同：
- :class:`DoaEstimator`：吃多通道音频块，输出 :class:`DoaResult`
  （方位角/有效性/坐标系/算法版本/可靠性指标）。
- 输入音频来自 BufferRegistry；输出封装为 ``DOA_ESTIMATE`` 事件发布。
- ``estimate`` 必须是纯计算（无设备依赖、无 Qt 依赖），便于合成测试。

诚实性约束（G3 关卡）：
- 无法确定方向时输出 ``valid=False``（unknown），不得输出随机方位；
- ``reliability`` 是算法自报指标，未经标定不得当作概率；
- 四麦真实几何与 channel_map 必须作为参数传入，不得写死猜测几何；
- 合成已知时延测试通过 ≠ 实测通过；真实数据验收须 G1 通过且有人工真值。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from echomeet.core.errors import DeviceError


@dataclass(frozen=True)
class ArrayGeometry:
    """麦克风阵列几何（米；坐标定义与标定 ID 绑定）。

    P2/G1 产出真实几何前，只允许使用明确标注的模拟几何（sim-calib）。
    """

    calibration_id: str
    positions: tuple[tuple[float, float, float], ...]  # 每通道 (x, y, z)
    channel_map_id: str

    @property
    def mic_count(self) -> int:
        return len(self.positions)


@dataclass(frozen=True)
class DoaResult:
    """一次方向估计结果。"""

    azimuth_deg: float | None  # None 表示 unknown（不得给随机值）
    valid: bool
    coordinate_frame: str  # "array" / "head" / "world_relative"
    algorithm: str  # 如 "gcc-phat/0.1"
    reliability: float | None = None  # 未标定不是概率
    mono_ns: int = 0  # 对应音频块采集时刻


class DoaEstimator(ABC):
    """声源方向估计接口（P4 实现）。"""

    @abstractmethod
    def estimate(self, audio_buffer, mono_ns: int) -> DoaResult:
        """对一帧多通道样本估计方向。

        audio_buffer: numpy 数组 shape=(sample, channel)；
        帧窗/重叠/VAD/TDOA 上界/多对融合均为 P4 实现内容。
        """

    @abstractmethod
    def configure(self, geometry: ArrayGeometry, sample_rate_hz: int) -> None:
        """绑定阵列几何与采样率（每次输出必须可追溯到该标定）。"""


class StubDoaEstimator(DoaEstimator):
    """占位实现：显式拒绝。"""

    def estimate(self, audio_buffer, mono_ns: int) -> DoaResult:  # pragma: no cover
        raise DeviceError(
            "DOA 估计尚未实现（P4/G3）：GCC-PHAT 与多对融合在 P4 开发；"
            "在此之前不得产生任何方向估计（包括合成值冒充）。"
        )

    def configure(self, geometry: ArrayGeometry, sample_rate_hz: int) -> None:  # pragma: no cover
        raise DeviceError("DOA 估计尚未实现（P4/G3）。")
