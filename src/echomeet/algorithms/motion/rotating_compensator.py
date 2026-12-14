"""头动补偿实装（P4/G3）。

作用：把阵列坐标系（array）里测到的声源方向，变换到头部坐标系（head）
与**局部世界参照系**（world_relative）。

数学：
- 阵列固连在头部，因此 array→head 就是**头部姿态的逆旋转**；
- 姿态用**完整旋转矩阵**（ZYX 内旋序：yaw→pitch→roll）表达，
  **不使用**"角度直接相加"这类简化 —— 那样在 pitch/roll 较大时会引入
  明显误差（路线图 P4 要求完整旋转矩阵）；
- world_relative 参照系由外部给定的"初始朝向"（磁力计首帧或人工设定）
  确定；没有该参照时输出 None 而不是伪造。

降级纪律（硬要求）：
- IMU 姿态缺失/过期 → ``azimuth_head_deg = None``，``compensated=False``，
  **不得**沿用上一帧姿态冒充；
- 姿态时戳必须单调递增，乱序帧被拒绝并计数；
- 姿态过期阈值可配（默认 200 ms），超过即视为不可用。

诚实性：姿态来自 IMU 时钟、音频来自设备时钟，两者**没有硬件同步**；
因此补偿按"最近姿态"外插/保持，并记录 ``imu_age_ns`` 供评测，
**不宣称**严格的时序对齐精度。
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from echomeet.algorithms.motion.compensator import (
    CompensationResult,
    HeadMotionCompensator,
)
from echomeet.core.angles import wrap180


@dataclass
class PoseSample:
    """一帧姿态（含时间戳）。"""

    roll_deg: float
    pitch_deg: float
    yaw_deg: float
    mono_ns: int


@dataclass
class CompensationDiagnostics:
    """补偿器统计。"""

    poses_accepted: int = 0
    poses_rejected_out_of_order: int = 0
    compensations: int = 0
    degradations_no_pose: int = 0
    degradations_stale_pose: int = 0
    degradations_no_reference: int = 0

    def describe(self) -> str:
        return (
            f"接受姿态 {self.poses_accepted}，拒绝乱序 {self.poses_rejected_out_of_order}；"
            f"补偿 {self.compensations} 次；"
            f"降级：无姿态 {self.degradations_no_pose}、姿态过期 "
            f"{self.degradations_stale_pose}、无世界参照 {self.degradations_no_reference}"
        )


def rotation_matrix(
    roll_deg: float, pitch_deg: float, yaw_deg: float
) -> tuple[tuple[float, float, float], ...]:
    """声学坐标系下的姿态旋转矩阵 R（体坐标 → 世界坐标）。

    坐标系定义（**本项目专用，与航空欧拉角约定不同**）：
    - **z = 正前方**（forward）
    - **y = 左方**（left）
    - **x = 上方**（up）

    姿态角定义：
    - ``yaw``   = 绕**竖直轴 up(x)** 旋转 —— 头左右转
    - ``pitch`` = 绕**左右轴 left(y)** 旋转 —— 头前后俯仰
    - ``roll``  = 绕**前后轴 forward(z)** 旋转 —— 头侧倾

    复合顺序（体 → 世界）：``R = Rz(roll) · Ry(pitch) · Rx(yaw)``。

    符号约定（与 ``core.angles`` 一致：**向左为正**）：
    - yaw 为正 = 头转向**左方**；此时真实位于正前方的物体，在 head 系中
      出现在**右侧**（负方位角）—— 这正是头动补偿要消除的偏差；
    - pitch 为正 = 头**上仰**；
    - roll 为正 = 头向**左肩**倾斜。

    实现说明：本坐标系为左手系（x 上、y 左、z 前），绕 up(x) 轴的**右手**
    定则会把正前方转向 −y（右）侧。要与"向左为正"一致，yaw 的三角函数
    取负号。pitch / roll 同理已在下方矩阵中按左手系展开。

    返回 3×3 矩阵（行优先），用法：``world = R @ body``。
    """
    r = math.radians(roll_deg)
    p = math.radians(pitch_deg)
    y = math.radians(-yaw_deg)  # 左手系 → "向左为正" 需要取负

    cr, sr = math.cos(r), math.sin(r)
    cp, sp = math.cos(p), math.sin(p)
    cy, sy = math.cos(y), math.sin(y)

    rx = (
        (1.0, 0.0, 0.0),
        (0.0, cy, -sy),
        (0.0, sy, cy),
    )
    ry = (
        (cp, 0.0, sp),
        (0.0, 1.0, 0.0),
        (-sp, 0.0, cp),
    )
    rz = (
        (cr, -sr, 0.0),
        (sr, cr, 0.0),
        (0.0, 0.0, 1.0),
    )
    return _matmul3(_matmul3(rz, ry), rx)


def _matmul3(
    a: tuple[tuple[float, float, float], ...],
    b: tuple[tuple[float, float, float], ...],
) -> tuple[tuple[float, float, float], ...]:
    """3×3 矩阵乘法（行优先）。"""
    return tuple(
        tuple(
            a[i][0] * b[0][k] + a[i][1] * b[1][k] + a[i][2] * b[2][k]
            for k in range(3)
        )
        for i in range(3)
    )


def apply_inverse_rotation(
    azimuth_deg: float, roll_deg: float, pitch_deg: float, yaw_deg: float
) -> float:
    """把 array 系方位角变换到 head / 世界参照系。

    **语义澄清（关键，曾在此处搞反过）**：
    阵列固连在头部，所以 array 系 = 体（body）系。而"head 系"在本项目里
    定义为**头部处于标准姿态（未转）时的坐标系**，它等价于世界参照系。
    因此补偿公式是**正向**旋转：

    ``v_world = R(roll, pitch, yaw) · v_array``

    再取水平面方位角。这就是"头动补偿"：把因头部转动而偏移的阵列测量
    值，转回世界参照方向。

    例（必须成立）：头向左转 30°，真实位于正前方的物体在 array 系中被
    测为 −30°；补偿后应回到 0°。
    """
    az = math.radians(azimuth_deg)
    # array 系水平方向向量 (0, sinθ, cosθ)：y 左、z 前
    vx = 0.0
    vy = math.sin(az)
    vz = math.cos(az)

    r = rotation_matrix(roll_deg, pitch_deg, yaw_deg)
    x = r[0][0] * vx + r[0][1] * vy + r[0][2] * vz
    y = r[1][0] * vx + r[1][1] * vy + r[1][2] * vz
    z = r[2][0] * vx + r[2][1] * vy + r[2][2] * vz

    norm = math.sqrt(x * x + y * y + z * z)
    if norm < 1e-12:
        return wrap180(azimuth_deg)
    # 投影到水平面后取方位角
    return wrap180(math.degrees(math.atan2(y / norm, z / norm)))


class RotatingHeadMotionCompensator(HeadMotionCompensator):
    """基于旋转矩阵的头动补偿器。

    ``set_world_reference`` 给出"局部世界参照"（通常是会话开始时的磁北朝向
    或人工设定的初始朝向）；未设置时 ``azimuth_world_relative_deg`` 为 None。
    """

    def __init__(self, max_pose_age_ns: int = 200_000_000) -> None:
        if max_pose_age_ns <= 0:
            raise ValueError(f"姿态有效期必须为正：{max_pose_age_ns}")
        self._max_pose_age_ns = max_pose_age_ns
        self._pose: PoseSample | None = None
        self._history=deque(maxlen=256)
        self._world_reference_yaw_deg: float | None = None
        self._diagnostics = CompensationDiagnostics()

    # ---- 配置 ----

    def set_world_reference(self, yaw_deg: float) -> None:
        """设置局部世界参照朝向（度）。

        典型用法：会话开始时记录磁力计朝向，作为"世界"零度。
        该值来自设备磁力计，**不是**真实地理方位。
        """
        self._world_reference_yaw_deg = wrap180(yaw_deg)

    def clear_world_reference(self) -> None:
        self._world_reference_yaw_deg = None

    @property
    def diagnostics(self) -> CompensationDiagnostics:
        return self._diagnostics

    @property
    def current_pose(self) -> PoseSample | None:
        return self._pose

    # ---- 姿态输入 ----

    def update_pose(
        self, roll_deg: float, pitch_deg: float, yaw_deg: float, mono_ns: int
    ) -> None:
        """喂入姿态。乱序或过期帧被拒绝并计数。"""
        if self._pose is not None and mono_ns <= self._pose.mono_ns:
            self._diagnostics.poses_rejected_out_of_order += 1
            return
        self._pose = PoseSample(
            roll_deg=roll_deg,
            pitch_deg=pitch_deg,
            yaw_deg=wrap180(yaw_deg),
            mono_ns=mono_ns,
        )
        self._diagnostics.poses_accepted += 1
        self._history.append(self._pose)

    # ---- 补偿 ----

    def compensate(self, azimuth_array_deg: float, mono_ns: int) -> CompensationResult:
        """按采集时刻做变换。

        ``mono_ns`` 是音频块的采集时刻（host monotonic）。
        姿态时戳与之同源（host monotonic），因此可以比较年龄。
        """
        pose = next((p for p in reversed(self._history) if p.mono_ns<=mono_ns),self._pose)
        if pose is None:
            self._diagnostics.degradations_no_pose += 1
            return CompensationResult(
                azimuth_array_deg=wrap180(azimuth_array_deg),
                azimuth_head_deg=None,
                azimuth_world_relative_deg=None,
                compensated=False,
                imu_age_ns=None,
            )

        age_ns = mono_ns - pose.mono_ns
        if age_ns < 0 or age_ns > self._max_pose_age_ns:
            # 姿态比音频还新（时戳错乱）或已过期 → 降级
            self._diagnostics.degradations_stale_pose += 1
            return CompensationResult(
                azimuth_array_deg=wrap180(azimuth_array_deg),
                azimuth_head_deg=None,
                azimuth_world_relative_deg=None,
                compensated=False,
                imu_age_ns=age_ns,
            )

        head_azimuth = apply_inverse_rotation(
            azimuth_array_deg, pose.roll_deg, pose.pitch_deg, pose.yaw_deg
        )

        world_relative: float | None = None
        if self._world_reference_yaw_deg is None:
            self._diagnostics.degradations_no_reference += 1
        else:
            world_relative = wrap180(head_azimuth - self._world_reference_yaw_deg)

        self._diagnostics.compensations += 1
        return CompensationResult(
            azimuth_array_deg=wrap180(azimuth_array_deg),
            azimuth_head_deg=head_azimuth,
            azimuth_world_relative_deg=world_relative,
            compensated=True,
            imu_age_ns=age_ns,
        )
