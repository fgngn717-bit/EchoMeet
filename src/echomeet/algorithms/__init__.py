"""算法层（P4/G3 实现）：无 Qt 依赖，可在纯 Python 环境单元测试。

- :mod:`echomeet.algorithms.doa.gcc_phat`：GCC-PHAT TDOA 估计
  （相位变换加权 + 亚采样插值 + 物理上界 + 能量 VAD）。
- :mod:`echomeet.algorithms.doa.geometry`：阵列几何（显式标定 ID；
  合成几何以 ``sim-`` 开头，绝不自动标记为已实测核对）。
- :mod:`echomeet.algorithms.doa.estimator`：多麦融合方向估计
  （共线几何走 1D 加权最小二乘，非共线几何走 3D 最小二乘）。
- :mod:`echomeet.algorithms.motion.rotating_compensator`：
  array → head → world_relative 头动补偿（完整旋转矩阵，非简化角度加法）。

诚实性：合成信号上的算法验证 **≠** 实测通过。G1（四路独立原始麦）与
G2（IMU 姿态方向核对）未通过前，不得对外宣称任何定位能力或精度数字。
"""

from echomeet.algorithms.doa.base import (
    ArrayGeometry,
    DoaEstimator,
    DoaResult,
    StubDoaEstimator,
)
from echomeet.algorithms.doa.estimator import GccPhatDoaEstimator
from echomeet.algorithms.doa.gcc_phat import TdoaResult, gcc_phat
from echomeet.algorithms.doa.geometry import (
    ArrayGeometry as RealArrayGeometry,
    linear_array,
    load_geometry,
    save_geometry,
)
from echomeet.algorithms.motion.compensator import (
    CompensationResult,
    HeadMotionCompensator,
    StubHeadMotionCompensator,
)
from echomeet.algorithms.motion.rotating_compensator import (
    RotatingHeadMotionCompensator,
    rotation_matrix,
)

__all__ = [
    "ArrayGeometry",
    "CompensationResult",
    "DoaEstimator",
    "DoaResult",
    "GccPhatDoaEstimator",
    "HeadMotionCompensator",
    "RealArrayGeometry",
    "RotatingHeadMotionCompensator",
    "StubDoaEstimator",
    "StubHeadMotionCompensator",
    "TdoaResult",
    "gcc_phat",
    "linear_array",
    "load_geometry",
    "rotation_matrix",
    "save_geometry",
]
