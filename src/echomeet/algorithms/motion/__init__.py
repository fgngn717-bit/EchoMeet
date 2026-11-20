"""姿态补偿。

- P1：接口预留（compensator.py：HeadMotionCompensator + 显式拒绝的占位实现）。
- P4/G3：array -> head -> world_relative 变换实现 —— 尚未实现。
"""

from echomeet.algorithms.motion.compensator import (
    CompensationResult,
    HeadMotionCompensator,
    StubHeadMotionCompensator,
)

__all__ = ["CompensationResult", "HeadMotionCompensator", "StubHeadMotionCompensator"]