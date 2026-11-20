"""时间基（P1）。

诚实性约束：
- ``monotonic_ns`` 是主机单调时钟读数，仅用于同一进程内的顺序与有效期判断。
- ``utc`` 是墙钟时间，可能回跳/跳变，只作人读标注，不参与排序或过期判断。
- 设备时钟（音频/IMU/相机各自的时间域）相互独立；在 P6 做偏移估计之前，
  任何代码不得声称"严格硬件同步"。
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from enum import Enum


class TimeDomain(str, Enum):
    """时间戳所属的时钟域。"""

    HOST_MONOTONIC = "host_monotonic"  # 主机单调时钟（envelope.monotonic_ns）
    HOST_UTC = "host_utc"  # 主机墙钟（envelope.utc）
    DEVICE_AUDIO = "device_audio"  # 音频设备时钟（P2 接入后才可用）
    DEVICE_IMU = "device_imu"  # IMU 采样时钟（P3 接入后才可用）
    DEVICE_CAMERA = "device_camera"  # 相机帧时钟（P5 接入后才可用）


def now_monotonic_ns() -> int:
    """当前主机单调时钟（纳秒）。事件排序与过期判断的唯一依据。"""
    return time.monotonic_ns()


def now_utc() -> datetime:
    """当前 UTC 墙钟时间（带时区，仅作人读标注）。"""
    return datetime.now(timezone.utc)
