"""统一事件模型（P1 冻结草案 schema 1.0-draft）。

设计要点（对应路线图 P1 / Codex P1 提示词）：
- 所有跨模块数据都必须封装为 :class:`EventEnvelope`，禁止自由拼接无校验 dict。
- 音频/视频大数据不进入 JSON：payload 只携带缓冲区引用（buffer_id），
  数据本体由采集/回放层的 BufferRegistry 管理。
- ``monotonic_ns``（主机单调时钟）与 ``utc``（墙钟）分开携带；
  ``time_domain`` 标注 payload 采样时钟域，设备时钟彼此独立，
  在 P6 做偏移估计前不声称严格硬件同步。
- ``origin`` 记录原始采集来源；回放时 envelope 本身的 source_mode 变为
  replay，但 origin 保留录制时的模式与源 ID，不丢失数据来源。
- 事件一经构造即校验；非法数据抛 :class:`~echomeet.core.errors.ProtocolError`，
  版本不兼容抛 :class:`~echomeet.core.errors.ProtocolVersionError`。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Mapping

from echomeet.core.angles import wrap180
from echomeet.core.errors import ProtocolError, ProtocolVersionError
from echomeet.core.protocol import EVENT_SCHEMA_VERSION
from echomeet.core.status import SourceMode
from echomeet.core.timebase import TimeDomain


class EventType(str, Enum):
    """事件类型。与 payload 类型一一对应（见 _PAYLOAD_TYPES）。"""

    AUDIO_FRAME = "audio_frame"
    IMU_POSE = "imu_pose"
    CAMERA_FRAME_REF = "camera_frame_ref"
    DOA_ESTIMATE = "doa_estimate"
    DEVICE_STATUS = "device_status"


class CoordinateFrame(str, Enum):
    """坐标系标识（P4 将实现 array -> head -> world_relative 变换）。"""

    ARRAY = "array"  # 麦克风阵列坐标系
    HEAD = "head"  # 头部坐标系（随头转动）
    WORLD_RELATIVE = "world_relative"  # 短时局部参照（转头前后可接续）
    CAMERA = "camera"  # 相机坐标系
    DISPLAY = "display"  # HUD 显示坐标系


#: DOA 事件允许出现的坐标系（方位角必须有明确声明的参照系）。
_DOA_FRAMES = frozenset({CoordinateFrame.ARRAY, CoordinateFrame.HEAD, CoordinateFrame.WORLD_RELATIVE})


# --------------------------------------------------------------------------
# payload 数据合同
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AudioPayload:
    """一帧多通道音频的引用。样本数据本体在 BufferRegistry 中，不进 JSON。"""

    buffer_id: str
    channel_count: int
    sample_rate_hz: int
    sample_count: int
    channel_map_id: str | None = None

    def __post_init__(self) -> None:
        if not self.buffer_id:
            raise ProtocolError("AudioPayload.buffer_id 不能为空")
        if self.channel_count < 1 or self.sample_rate_hz < 1 or self.sample_count < 1:
            raise ProtocolError(
                f"AudioPayload 通道数/采样率/样本数必须为正整数："
                f"{self.channel_count}/{self.sample_rate_hz}/{self.sample_count}"
            )


@dataclass(frozen=True)
class ImuPayload:
    """一次姿态采样。roll/pitch/yaw 单位为度，yaw 统一 wrap 到 [-180, 180)。"""

    roll_deg: float
    pitch_deg: float
    yaw_deg: float
    gyro_dps: tuple[float, float, float] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "yaw_deg", wrap180(self.yaw_deg))
        if not (-90.0 <= self.roll_deg <= 90.0):
            raise ProtocolError(f"ImuPayload.roll_deg 超出物理范围 [-90, 90]：{self.roll_deg}")
        if not (-90.0 <= self.pitch_deg <= 90.0):
            raise ProtocolError(f"ImuPayload.pitch_deg 超出物理范围 [-90, 90]：{self.pitch_deg}")


@dataclass(frozen=True)
class CameraPayload:
    """一帧相机图像的引用。像素数据本体不进 JSON。"""

    buffer_id: str
    frame_index: int
    width: int
    height: int
    pixel_format: str = "bgr24"

    def __post_init__(self) -> None:
        if not self.buffer_id:
            raise ProtocolError("CameraPayload.buffer_id 不能为空")
        if self.frame_index < 0 or self.width < 1 or self.height < 1:
            raise ProtocolError(
                f"CameraPayload frame_index/width/height 非法："
                f"{self.frame_index}/{self.width}/{self.height}"
            )


@dataclass(frozen=True)
class DoaPayload:
    """一次声源方向估计。

    valid=False 表示算法无法确定方向（unknown），此时 azimuth_deg 无意义，
    下游必须显示"未知"而不是随机方位。
    reliability 是算法自报的可靠性指标，未经标定不得当作概率解释。
    mirror_azimuth_array_deg 是阵列坐标系下同样符合测量的镜像候选角。
    """

    azimuth_deg: float
    valid: bool
    algorithm: str
    reliability: float | None = None
    elevation_deg: float | None = None
    azimuth_array_deg: float | None = None
    compensated: bool = False
    imu_age_ns: int | None = None
    mirror_azimuth_array_deg: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "azimuth_deg", wrap180(self.azimuth_deg))
        if self.mirror_azimuth_array_deg is not None:
            object.__setattr__(self, "mirror_azimuth_array_deg", wrap180(self.mirror_azimuth_array_deg))
        if not self.algorithm:
            raise ProtocolError("DoaPayload.algorithm 不能为空（必须可追溯算法版本）")
        if self.reliability is not None and not (0.0 <= self.reliability <= 1.0):
            raise ProtocolError(f"DoaPayload.reliability 超出 [0, 1]：{self.reliability}")


@dataclass(frozen=True)
class DeviceStatusPayload:
    """设备状态变化事件（连接、断开、错误等）。"""

    kind: str
    state: str
    detail: str = ""

    def __post_init__(self) -> None:
        if not self.kind or not self.state:
            raise ProtocolError("DeviceStatusPayload.kind/state 不能为空")


_PAYLOAD_TYPES: Mapping[EventType, type] = {
    EventType.AUDIO_FRAME: AudioPayload,
    EventType.IMU_POSE: ImuPayload,
    EventType.CAMERA_FRAME_REF: CameraPayload,
    EventType.DOA_ESTIMATE: DoaPayload,
    EventType.DEVICE_STATUS: DeviceStatusPayload,
}

_PAYLOAD_NAMES: Mapping[str, type] = {cls.__name__: cls for cls in _PAYLOAD_TYPES.values()}


@dataclass(frozen=True)
class OriginInfo:
    """原始采集来源。回放时保留录制时刻的模式与源 ID。"""

    mode: SourceMode
    source_id: str

    def __post_init__(self) -> None:
        if not self.source_id:
            raise ProtocolError("OriginInfo.source_id 不能为空")


# --------------------------------------------------------------------------
# EventEnvelope
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class EventEnvelope:
    """跨模块、跨窗口分发的统一事件信封。"""

    event_id: str
    session_id: str
    sequence: int
    event_type: EventType
    source_mode: SourceMode
    source_id: str
    monotonic_ns: int
    time_domain: TimeDomain = TimeDomain.HOST_MONOTONIC
    utc: datetime | None = None
    coordinate_frame: CoordinateFrame = CoordinateFrame.ARRAY
    calibration_id: str | None = None
    confidence: float | None = None
    expires_monotonic_ns: int | None = None
    payload: Any = None
    schema_version: str = EVENT_SCHEMA_VERSION
    origin: OriginInfo | None = None  # None 表示来源即自身（live/simulated 直采）

    def __post_init__(self) -> None:
        if self.schema_version != EVENT_SCHEMA_VERSION:
            raise ProtocolVersionError(
                f"事件 schema 版本不兼容：事件 {self.schema_version}，"
                f"当前运行时 {EVENT_SCHEMA_VERSION}"
            )
        if not self.event_id or not self.session_id or not self.source_id:
            raise ProtocolError("event_id/session_id/source_id 不能为空")
        if self.sequence < 0:
            raise ProtocolError(f"sequence 必须为非负整数：{self.sequence}")
        if self.monotonic_ns < 0:
            raise ProtocolError(f"monotonic_ns 必须为非负整数：{self.monotonic_ns}")
        if self.confidence is not None and not (0.0 <= self.confidence <= 1.0):
            raise ProtocolError(f"confidence 超出 [0, 1]：{self.confidence}")
        if self.expires_monotonic_ns is not None and self.expires_monotonic_ns <= self.monotonic_ns:
            raise ProtocolError(
                f"有效期必须晚于事件采集时刻：expires={self.expires_monotonic_ns}, "
                f"captured={self.monotonic_ns}"
            )

        expected = _PAYLOAD_TYPES.get(self.event_type)
        if expected is None or not isinstance(self.payload, expected):
            raise ProtocolError(
                f"事件类型 {self.event_type.value} 的 payload 必须是 "
                f"{expected.__name__ if expected else '受支持类型'}，"
                f"实际为 {type(self.payload).__name__}"
            )

        if self.event_type is EventType.DOA_ESTIMATE and self.coordinate_frame not in _DOA_FRAMES:
            raise ProtocolError(
                f"DOA_ESTIMATE 不允许使用坐标系 {self.coordinate_frame.value}，"
                f"允许：{sorted(f.value for f in _DOA_FRAMES)}"
            )

        if self.origin is None:
            object.__setattr__(
                self, "origin", OriginInfo(mode=self.source_mode, source_id=self.source_id)
            )

    # ---- 序列化 ----

    def to_dict(self) -> dict[str, Any]:
        """转为 JSON 兼容 dict（音频/视频大数据不包含在内）。"""
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "session_id": self.session_id,
            "sequence": self.sequence,
            "event_type": self.event_type.value,
            "source_mode": self.source_mode.value,
            "source_id": self.source_id,
            "monotonic_ns": self.monotonic_ns,
            "time_domain": self.time_domain.value,
            "utc": self.utc.isoformat() if self.utc else None,
            "coordinate_frame": self.coordinate_frame.value,
            "calibration_id": self.calibration_id,
            "confidence": self.confidence,
            "expires_monotonic_ns": self.expires_monotonic_ns,
            "payload_type": type(self.payload).__name__,
            "payload": _payload_to_dict(self.payload),
            "origin": {"mode": self.origin.mode.value, "source_id": self.origin.source_id},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EventEnvelope":
        """从 dict 重建 envelope；schema 版本不兼容立即报错。"""
        try:
            schema_version = data["schema_version"]
            event_type = EventType(data["event_type"])
            payload_cls = _PAYLOAD_TYPES[event_type]
            payload_data = data["payload"]
            if not isinstance(payload_data, dict):
                raise ProtocolError("payload 必须是对象")
            payload = payload_cls(**{k: v for k, v in payload_data.items()})
            utc_raw = data.get("utc")
            origin_raw = data.get("origin")
            return cls(
                schema_version=schema_version,
                event_id=data["event_id"],
                session_id=data["session_id"],
                sequence=data["sequence"],
                event_type=event_type,
                source_mode=SourceMode(data["source_mode"]),
                source_id=data["source_id"],
                monotonic_ns=data["monotonic_ns"],
                time_domain=TimeDomain(data.get("time_domain", TimeDomain.HOST_MONOTONIC.value)),
                utc=datetime.fromisoformat(utc_raw) if utc_raw else None,
                coordinate_frame=CoordinateFrame(data.get("coordinate_frame", CoordinateFrame.ARRAY.value)),
                calibration_id=data.get("calibration_id"),
                confidence=data.get("confidence"),
                expires_monotonic_ns=data.get("expires_monotonic_ns"),
                payload=payload,
                origin=OriginInfo(
                    mode=SourceMode(origin_raw["mode"]),
                    source_id=origin_raw["source_id"],
                )
                if origin_raw
                else None,
            )
        except ProtocolVersionError:
            raise
        except ProtocolError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise ProtocolError(f"事件 dict 结构非法：{exc}") from exc


def _payload_to_dict(payload: Any) -> dict[str, Any]:
    if not is_dataclass(payload):
        raise ProtocolError(f"payload 必须是 dataclass：{type(payload).__name__}")
    fields = asdict(payload)
    if isinstance(payload, DoaPayload) and payload.mirror_azimuth_array_deg is None:
        fields.pop("mirror_azimuth_array_deg")
    return fields
