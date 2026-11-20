"""角度工具（P1）。

方位角统一约定：单位度，范围 [-180, 180)，0° 为正前方，正方向为向左
（逆时针，右手系、y 轴向上）。所有涉及角度的事件校验与 DOA 计算都使用
本模块的环绕函数，避免各模块各写一套 ±180 处理。
"""

from __future__ import annotations

import math


def wrap180(angle_deg: float) -> float:
    """把任意角度映射到 [-180, 180)。"""
    wrapped = math.fmod(angle_deg + 180.0, 360.0)
    if wrapped < 0:
        wrapped += 360.0
    return wrapped - 180.0


def circular_distance(a_deg: float, b_deg: float) -> float:
    """两个角度的圆周距离（度，范围 [0, 180]）。"""
    return abs(wrap180(a_deg - b_deg))
