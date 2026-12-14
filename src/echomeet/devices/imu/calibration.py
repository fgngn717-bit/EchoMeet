"""头部姿态标定与 yaw 处理（P3/G2）。

三个独立概念，代码里绝不混用：

1. **安装方向（mount）**：IMU 芯片坐标轴与佩戴者头部坐标轴的对应关系。用
   ``ImuMount`` 描述"设备 +X 指向头部哪个方向"。未实测核对的默认值是
   ``IDENTITY``（假设对齐），但这个假设必须在 G2 报告中显式声明为**未验证**。
2. **归零（zero / heading offset）**：用户"面向正前方"时把当前 yaw 记为 0°。
   归零是**会话内的相对基准**，不是世界坐标。
3. **漂移（drift）**：磁力计/陀螺积分产生的缓慢偏差。任何实现都不得宣称
   "绝对 yaw 无漂移"；本模块只提供观测与告警，不做无限期补偿承诺。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from echomeet.core.angles import wrap180

#: 未实测核对时的安装方向（假设设备轴与头部轴对齐）。
#: G2 报告必须写明该假设是否已由直尺/标记实测确认。
MOUNT_VERIFIED_DEFAULT = False


@dataclass(frozen=True)
class ImuMount:
    """IMU 装配方向（设备坐标 -> 头部坐标的半整数旋转）。

    用 90° 整数倍旋转描述装配，避免引入未验证的任意旋转：
    - ``yaw_offset_deg``：设备 +X 绕 Z 轴相对头部正前方旋转的角度；
    - ``invert_roll`` / ``invert_pitch`` / ``invert_yaw``：轴反向（贴装反转时使用）；
    - ``verified``：是否已由实机核对（G2）。False 时上层必须显示"安装方向未验证"。
    """

    yaw_offset_deg: float = 0.0
    invert_roll: bool = False
    invert_pitch: bool = False
    invert_yaw: bool = False
    verified: bool = MOUNT_VERIFIED_DEFAULT

    def to_head_angles(
        self, roll_deg: float, pitch_deg: float, yaw_deg: float
    ) -> tuple[float, float, float]:
        """把设备欧拉角转换为头部欧拉角（仅水平装配旋转 + 轴向反转）。

        说明：只做 yaw 绕转不构成完整三维姿态变换（俯仰/侧倾时需矩阵运算），
        这正是 docs/04 §6.2 强调的"简单角度加法只适用于受控简化测试"。
        P4 的补偿器必须使用完整旋转变换；本方法只用于 P3 的装配方向核对。
        """
        r = -roll_deg if self.invert_roll else roll_deg
        p = -pitch_deg if self.invert_pitch else pitch_deg
        y = -yaw_deg if self.invert_yaw else yaw_deg
        return r, p, wrap180(y - self.yaw_offset_deg)

    def describe(self) -> str:
        state = "已实测核对" if self.verified else "未验证（假设对齐）"
        return (
            f"装配方向：yaw 偏转 {self.yaw_offset_deg:+.1f}°"
            f"，反转 roll/pitch/yaw="
            f"{self.invert_roll}/{self.invert_pitch}/{self.invert_yaw}；{state}"
        )


@dataclass(frozen=True)
class ZeroCalibration:
    """头部朝向归零记录（会话内的相对基准）。"""

    yaw_offset_deg: float
    sample_count: int
    method: str

    def apply(self, yaw_deg: float) -> float:
        """把设备/头部 yaw 减去归零偏移，wrap 到 [-180, 180)。"""
        return wrap180(yaw_deg - self.yaw_offset_deg)

    def describe(self) -> str:
        return (
            f"归零：偏移 {self.yaw_offset_deg:+.2f}°（{self.sample_count} 帧均值，"
            f"方式：{self.method}）；这是相对基准，非世界坐标"
        )


def compute_zero_calibration(
    yaw_samples: list[float], method: str = "静止平均"
) -> ZeroCalibration:
    """用若干静止 yaw 采样计算归零偏移。

    用圆周均值（对 sine/cosine 取平均后 atan2），避免在 ±180° 跨越处算出
    中间错误值。samples 为空时抛 ValueError（不允许静默归零为 0）。
    """
    if not yaw_samples:
        raise ValueError("计算归零需要至少一个 yaw 采样")
    sin_sum = sum(math.sin(math.radians(y)) for y in yaw_samples)
    cos_sum = sum(math.cos(math.radians(y)) for y in yaw_samples)
    if abs(sin_sum) < 1e-12 and abs(cos_sum) < 1e-12:
        raise ValueError("yaw 采样在圆周上完全抵消，无法确定归零偏移（数据异常）")
    mean_deg = math.degrees(math.atan2(sin_sum, cos_sum))
    return ZeroCalibration(
        yaw_offset_deg=wrap180(mean_deg),
        sample_count=len(yaw_samples),
        method=method,
    )


def unwrap_sequence(yaw_deg_list: list[float]) -> list[float]:
    """把 wrap 到 [-180,180) 的 yaw 序列展开为连续序列（消除 ±180 跳变）。

    用途：航向累计转角统计、漂移观测、绘图。展开后的数值可能超出 ±180，
    这是**累计角**而非瞬时角，含义不同，不可混用。
    """
    if not yaw_deg_list:
        return []
    unwrapped = [yaw_deg_list[0]]
    for value in yaw_deg_list[1:]:
        delta = wrap180(value - unwrapped[-1])
        unwrapped.append(unwrapped[-1] + delta)
    return unwrapped


@dataclass(frozen=True)
class DriftReport:
    """静止漂移观测结果（G2 证据，不预设"无漂移"）。"""

    duration_s: float
    sample_count: int
    start_yaw_deg: float
    end_yaw_deg: float
    drift_deg: float
    drift_rate_dps: float

    def describe(self) -> str:
        return (
            f"漂移观测：{self.duration_s:.1f}s / {self.sample_count} 帧，"
            f"Δyaw={self.drift_deg:+.2f}°（{self.drift_rate_dps:+.4f} °/s）；"
            "磁力计朝向不当作绝对世界方向"
        )


def measure_drift(
    yaw_deg_list: list[float],
    timestamps_s: list[float],
) -> DriftReport:
    """在"设备静止"前提下估算 yaw 漂移。

    要求调用方保证采样期间确实静止；本函数只做算术，不做静止判定。
    用圆周最短路径（wrap180）计算首末差，避免 ±180 处误判成大漂移。
    """
    if len(yaw_deg_list) < 2 or len(timestamps_s) != len(yaw_deg_list):
        raise ValueError("漂移测量需要至少 2 个采样且时间戳数量一致")
    duration = timestamps_s[-1] - timestamps_s[0]
    if duration <= 0:
        raise ValueError(f"时间跨度必须为正：{duration}")
    drift = wrap180(yaw_deg_list[-1] - yaw_deg_list[0])
    return DriftReport(
        duration_s=duration,
        sample_count=len(yaw_deg_list),
        start_yaw_deg=yaw_deg_list[0],
        end_yaw_deg=yaw_deg_list[-1],
        drift_deg=drift,
        drift_rate_dps=drift / duration,
    )
