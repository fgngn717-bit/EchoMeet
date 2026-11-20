"""头动补偿器接口（P4/G3 预留）。

接口合同：
- :class:`HeadMotionCompensator`：把 array 坐标系的声向变换到 head /
  world_relative 坐标系，保存补偿前结果与补偿后结果；
- 支持 yaw ±180° 环绕；IMU 数据缺失/过期时降级为"仅 array 方向 +
  明确标注未补偿"，不得静默沿用旧姿态。

坐标约定（与 ``core.angles`` 一致）：0° 正前方，向左为正（右手系）。
实现属 P4；真实 IMU 时延/漂移特性须 P3 实测后进入参数。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from echomeet.core.errors import DeviceError


@dataclass(frozen=True)
class CompensationResult:
    """补偿结果：同时保留补偿前后，供对照评测（路线图 4 节要求）。"""

    azimuth_array_deg: float
    azimuth_head_deg: float | None  # None = IMU 不可用，未补偿
    azimuth_world_relative_deg: float | None  # None = 局部参照不可用
    compensated: bool
    imu_age_ns: int | None = None


class HeadMotionCompensator(ABC):
    """array -> head -> world_relative 方向变换接口（P4 实现）。"""

    @abstractmethod
    def compensate(
        self,
        azimuth_array_deg: float,
        mono_ns: int,
    ) -> CompensationResult:
        """按采集时刻最近的有效姿态做变换。"""

    @abstractmethod
    def update_pose(self, roll_deg: float, pitch_deg: float, yaw_deg: float, mono_ns: int) -> None:
        """喂入 IMU 姿态（时间戳过期/乱序由实现拒绝并统计）。"""


class StubHeadMotionCompensator(HeadMotionCompensator):
    """占位实现：显式拒绝。"""

    def compensate(self, azimuth_array_deg: float, mono_ns: int) -> CompensationResult:  # pragma: no cover
        raise DeviceError("头动补偿尚未实现（P4/G3）。")

    def update_pose(self, roll_deg: float, pitch_deg: float, yaw_deg: float, mono_ns: int) -> None:  # pragma: no cover
        raise DeviceError("头动补偿尚未实现（P4/G3）。")
