"""声源方向估计。

- P1：接口预留（base.py：DoaEstimator / ArrayGeometry / DoaResult + 显式拒绝的占位实现）。
- P4/G3：GCC-PHAT、TDOA 上界、多对融合实现 —— 尚未实现。
"""

from echomeet.algorithms.doa.base import (
    ArrayGeometry,
    DoaEstimator,
    DoaResult,
    StubDoaEstimator,
)

__all__ = ["ArrayGeometry", "DoaEstimator", "DoaResult", "StubDoaEstimator"]