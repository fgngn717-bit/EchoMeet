"""IMU 设备适配（WT901C-TTL 目标设备）。

- P0：串口枚举（probe.py）。
- P1：接口预留（stream.py：ImuStream / WitFrameParser + 显式拒绝的占位实现）。
- P3/G2：WIT 协议帧解码（protocol.py）、增量解析（parser.py）、
  标定与漂移观测（calibration.py）、串口实现（serial_reader.py）。
  **轴向/正方向/归零方式仍需实机三场景实测核对**。
"""

from echomeet.devices.imu.calibration import (
    DriftReport,
    ImuMount,
    ZeroCalibration,
    compute_zero_calibration,
    measure_drift,
    unwrap_sequence,
)
from echomeet.devices.imu.parser import FrameRingBuffer, IncrementalWitFrameParser
from echomeet.devices.imu.protocol import (
    FRAME_LENGTH,
    FrameType,
    WitFrame,
    build_angle_frame,
    build_command,
    build_gyro_frame,
    compute_checksum,
    decode_angle,
    decode_frame,
    decode_gyro,
    verify_checksum,
)
from echomeet.devices.imu.serial_reader import (
    ConnectionStats,
    ImuReadResult,
    Wt901cImuStream,
    list_serial_ports,
)
from echomeet.devices.imu.stream import (
    ImuSample,
    ImuStream,
    ParserStats,
    StubImuStream,
    StubWitFrameParser,
    WitFrameParser,
)

__all__ = [
    "FRAME_LENGTH",
    "ConnectionStats",
    "DriftReport",
    "FrameRingBuffer",
    "FrameType",
    "ImuMount",
    "ImuReadResult",
    "ImuSample",
    "ImuStream",
    "IncrementalWitFrameParser",
    "ParserStats",
    "StubImuStream",
    "StubWitFrameParser",
    "WitFrame",
    "WitFrameParser",
    "Wt901cImuStream",
    "ZeroCalibration",
    "build_angle_frame",
    "build_command",
    "build_gyro_frame",
    "compute_checksum",
    "compute_zero_calibration",
    "decode_angle",
    "decode_frame",
    "decode_gyro",
    "list_serial_ports",
    "measure_drift",
    "unwrap_sequence",
    "verify_checksum",
]
