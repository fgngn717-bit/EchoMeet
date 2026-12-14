"""WIT 标准协议帧级解析（P3/G2）。

协议事实来源（官方 WIT Standard Communication Protocol，见 docs/04 §11）：
- 上行数据帧固定 **11 字节**：``0x55`` 前导 + ``TYPE`` + 8 字节数据 + ``SUM`` 校验；
- 校验和为 **加法校验（低 8 位）**：``SUM = 0x55 + TYPE + D1L + D1H + ... + D4H``（模 256）；
- 下行命令帧固定 **5 字节**：``0xFF 0xAA`` 前导 + 寄存器地址 + 2 字节值。

本模块只做**帧级解码**，不涉及串口（串口见 ``devices/imu/serial_reader.py``）。
诚实性约束：
- 角度/角速度的换算系数取自官方公式（角度 ``/32768*180°``，角速度 ``/32768*2000°/s``）；
- 设备安装轴向、旋转正方向与归零方式必须由实机核对（G2），本模块**不假定**任何
  轴向映射，输出的 roll/pitch/yaw 是**设备自身坐标系**下的原始欧拉角；
- 磁力计融合出的 yaw 不代表绝对世界方向（漂移/磁干扰）��这一点由调用方在
  UI 与报告中显式标注，本模块不隐藏也不放大该语义。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from enum import IntEnum

from echomeet.core.angles import wrap180

#: 上行帧长度（字节）：0x55 + TYPE + 8 数据 + SUM
FRAME_LENGTH = 11

#: 下行命令帧长度（字节）：0xFF 0xAA + ADDR + VALUE_L + VALUE_H
COMMAND_LENGTH = 5

#: 行前导字节
HEADER = 0x55

#: 命令前导字节
COMMAND_HEADER = b"\xff\xaa"


class FrameType(IntEnum):
    """WIT 上行帧类型（官方协议 TYPE 表）。"""

    TIME = 0x50
    ACCELERATION = 0x51
    ANGULAR_VELOCITY = 0x52
    ANGLE = 0x53
    MAGNETIC = 0x54
    PORT = 0x55
    BAROMETRIC = 0x56
    LATITUDE_LONGITUDE = 0x57
    GROUND_SPEED = 0x58
    QUATERNION = 0x59
    GPS_ACCURACY = 0x5A
    READ = 0x5F


#: 角度换算系数：value / 32768 * 180°
ANGLE_SCALE = 180.0 / 32768.0

#: 角速度换算系数：value / 32768 * 2000 °/s
GYRO_SCALE = 2000.0 / 32768.0

#: 加速度换算系数：value / 32768 * 16 g
ACCEL_SCALE = 16.0 / 32768.0


def compute_checksum(frame: bytes) -> int:
    """按官方规则计算帧校验和（低 8 位）。

    ``SUM = 0x55 + TYPE + DATA1L + DATA1H + ... + DATA4H``（模 256）。
    参数可以是前 10 字节（待签名）或完整 11 字节（含已有 SUM 的帧）。
    """
    if len(frame) == FRAME_LENGTH:
        payload = frame[: FRAME_LENGTH - 1]
    elif len(frame) == FRAME_LENGTH - 1:
        payload = frame
    else:
        raise ValueError(
            f"计算校验和需要 {FRAME_LENGTH - 1} 或 {FRAME_LENGTH} 字节：{len(frame)}"
        )
    if payload[0] != HEADER:
        raise ValueError(f"帧首字节必须为 0x55：0x{payload[0]:02X}")
    return sum(payload) & 0xFF


def verify_checksum(frame: bytes) -> bool:
    """校验一帧的加法校验和。"""
    if len(frame) != FRAME_LENGTH or frame[0] != HEADER:
        return False
    return compute_checksum(frame) == frame[FRAME_LENGTH - 1]


def _s16(low: int, high: int) -> int:
    """组合低/高字节为有符号 16 位整数。"""
    value = (high << 8) | low
    return value - 0x10000 if value & 0x8000 else value


@dataclass(frozen=True)
class AngleFrame:
    """0x53 角度帧解析结果（设备自身坐标系，单位度）。"""

    roll_deg: float
    pitch_deg: float
    yaw_deg: float
    version: int

    @property
    def yaw_wrapped_deg(self) -> float:
        """yaw 归一化到 [-180, 180)。"""
        return wrap180(self.yaw_deg)


@dataclass(frozen=True)
class GyroFrame:
    """0x52 角速度帧解析结果（设备自身坐标系，单位 °/s）。"""

    wx_dps: float
    wy_dps: float
    wz_dps: float
    voltage: float | None = None


@dataclass(frozen=True)
class AccelFrame:
    """0x51 加速度帧解析结果（单位 g）。"""

    ax_g: float
    ay_g: float
    az_g: float
    temperature_c: float | None = None


@dataclass(frozen=True)
class WitFrame:
    """一次成功解析的上行帧。

    ``payload`` 按帧类型持有 AngleFrame/GyroFrame/AccelFrame 或 None；
    未识别的帧类型同样会被接受（校验通过即视为合法帧），但 payload 为 None。
    """

    frame_type: int
    payload: AngleFrame | GyroFrame | AccelFrame | None = None
    raw: bytes = field(default=b"", repr=False)

    @property
    def is_angle(self) -> bool:
        return self.frame_type == FrameType.ANGLE

    @property
    def is_gyro(self) -> bool:
        return self.frame_type == FrameType.ANGULAR_VELOCITY

    @property
    def is_accel(self) -> bool:
        return self.frame_type == FrameType.ACCELERATION


def decode_angle(frame: bytes) -> AngleFrame:
    """解析 0x53 角度帧。

    布局（官方）：``55 53 RollL RollH PitchL PitchH YawL YawH VL VH SUM``
    换算：``角度 = ((H<<8)|L) / 32768 * 180``。
    """
    if len(frame) != FRAME_LENGTH or frame[0] != HEADER or frame[1] != FrameType.ANGLE:
        raise ValueError("不是合法的 0x53 角度帧")
    roll = _s16(frame[2], frame[3]) * ANGLE_SCALE
    pitch = _s16(frame[4], frame[5]) * ANGLE_SCALE
    yaw = _s16(frame[6], frame[7]) * ANGLE_SCALE
    version = (frame[9] << 8) | frame[8]
    return AngleFrame(roll_deg=roll, pitch_deg=pitch, yaw_deg=yaw, version=version)


def decode_gyro(frame: bytes) -> GyroFrame:
    """解析 0x52 角速度帧。

    布局（官方）：``55 52 WxL WxH WyL WyH WzL WzH VolL VolH SUM``
    换算：``角速度 = ((H<<8)|L) / 32768 * 2000 °/s``。
    电压在非蓝牙产品上无效，此处返回 None 以示"不可用"而非编造数值。
    """
    if len(frame) != FRAME_LENGTH or frame[0] != HEADER or frame[1] != FrameType.ANGULAR_VELOCITY:
        raise ValueError("不是合法的 0x52 角速度帧")
    wx = _s16(frame[2], frame[3]) * GYRO_SCALE
    wy = _s16(frame[4], frame[5]) * GYRO_SCALE
    wz = _s16(frame[6], frame[7]) * GYRO_SCALE
    return GyroFrame(wx_dps=wx, wy_dps=wy, wz_dps=wz, voltage=None)


def decode_accel(frame: bytes) -> AccelFrame:
    """解析 0x51 加速度帧。

    布局（官方）：``55 51 AxL AxH AyL AyH AzL AzH TL TH SUM``
    换算：``加速度 = ((H<<8)|L) / 32768 * 16 g``，温度 ``= ((TH<<8)|TL) / 100 ℃``。
    """
    if len(frame) != FRAME_LENGTH or frame[0] != HEADER or frame[1] != FrameType.ACCELERATION:
        raise ValueError("不是合法的 0x51 加速度帧")
    ax = _s16(frame[2], frame[3]) * ACCEL_SCALE
    ay = _s16(frame[4], frame[5]) * ACCEL_SCALE
    az = _s16(frame[6], frame[7]) * ACCEL_SCALE
    temp = ((frame[9] << 8) | frame[8]) / 100.0
    return AccelFrame(ax_g=ax, ay_g=ay, az_g=az, temperature_c=temp)


def decode_frame(frame: bytes) -> WitFrame:
    """按帧类型解析一个已通过校验的 11 字节帧。"""
    frame_type = frame[1]
    payload: AngleFrame | GyroFrame | AccelFrame | None = None
    if frame_type == FrameType.ANGLE:
        payload = decode_angle(frame)
    elif frame_type == FrameType.ANGULAR_VELOCITY:
        payload = decode_gyro(frame)
    elif frame_type == FrameType.ACCELERATION:
        payload = decode_accel(frame)
    return WitFrame(frame_type=frame_type, payload=payload, raw=bytes(frame))


def build_frame(frame_type: int, data: bytes) -> bytes:
    """构造一个合法的 11 字节上行帧（供夹具与自测使用）。

    data 必须正好 8 字节；校验和按官方规则自动计算。
    """
    if len(data) != FRAME_LENGTH - 3:
        raise ValueError(f"数据段必须为 8 字节：{len(data)}")
    frame = bytes([HEADER, frame_type]) + data
    return frame + bytes([compute_checksum(frame)])


def build_angle_frame(
    roll_deg: float,
    pitch_deg: float,
    yaw_deg: float,
    version: int = 0,
) -> bytes:
    """按 0x53 官方布局构造角度帧（测试夹具用）。"""
    def enc(angle: float) -> bytes:
        raw = int(round(angle / ANGLE_SCALE))
        raw = max(-32768, min(32767, raw))
        return struct.pack("<h", raw)

    return build_frame(
        FrameType.ANGLE,
        enc(roll_deg) + enc(pitch_deg) + enc(yaw_deg) + struct.pack("<H", version & 0xFFFF),
    )


def build_gyro_frame(
    wx_dps: float,
    wy_dps: float,
    wz_dps: float,
    voltage_raw: int = 0,
) -> bytes:
    """按 0x52 官方布局构造角速度帧（测试夹具用）。"""

    def enc(value: float) -> bytes:
        raw = int(round(value / GYRO_SCALE))
        raw = max(-32768, min(32767, raw))
        return struct.pack("<h", raw)

    return build_frame(
        FrameType.ANGULAR_VELOCITY,
        enc(wx_dps) + enc(wy_dps) + enc(wz_dps) + struct.pack("<H", voltage_raw & 0xFFFF),
    )


def build_accel_frame(ax_g: float, ay_g: float, az_g: float, temperature_c: float = 25.0) -> bytes:
    """按 0x51 官方布局构造加速度帧（测试夹具用）。"""

    def enc(value: float) -> bytes:
        raw = int(round(value / ACCEL_SCALE))
        raw = max(-32768, min(32767, raw))
        return struct.pack("<h", raw)

    return build_frame(
        FrameType.ACCELERATION,
        enc(ax_g)
        + enc(ay_g)
        + enc(az_g)
        + struct.pack("<H", int(round(temperature_c * 100)) & 0xFFFF),
    )


def build_command(register: int, value: int) -> bytes:
    """构造 5 字节下行命令帧（``FF AA ADDR VALUE_L VALUE_H``）。

    官方要求：修改寄存器前先解锁（0xFF 0xAA 0x69 0x88 0xB5），修改后保存
    （0xFF 0xAA 0x00 0x00 0x00）。本函数只负责组装，不代替用户决策 ——
    调用方必须显式确认是否执行写入类操作。
    """
    if not 0 <= register <= 0xFF:
        raise ValueError(f"寄存器地址越界：{register}")
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"寄存器值越界：{value}")
    return COMMAND_HEADER + bytes([register]) + struct.pack("<H", value)


#: 解锁命令（官方：10 秒内不发送命令会被锁定）
UNLOCK_COMMAND = bytes([0xFF, 0xAA, 0x69, 0x88, 0xB5])

#: 保存命令（官方：修改后保存并重启生效）
SAVE_COMMAND = bytes([0xFF, 0xAA, 0x00, 0x00, 0x00])


@dataclass(frozen=True)
class RegisterWrite:
    """一次寄存器写入请求（供 P3 标定使用，需用户显式确认后才执行）。

    记录 ``register``/``value`` 与中文说明，便于在日志与验收报告中追溯
    "谁在什么前提下改了什么设备配置"。
    """

    register: int
    value: int
    reason: str

    def to_command(self) -> bytes:
        return build_command(self.register, self.value)
