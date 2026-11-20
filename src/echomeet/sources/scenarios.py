"""确定性模拟夹具（P1）。

用途：在无硬件阶段为事件总线、回放、双窗口分发与过期/失联逻辑提供
可复现的测试序列。全部夹具满足：
- 纯函数构造，无随机数；同一夹具两次构建产生完全相同的步骤；
- event_id 用 uuid5 从 (scenario_id, index) 派生，重放/重建后保持不变；
- payload 数值明确标注为合成数据（simulated），不得冒充实测。

夹具覆盖路线图 P1 要求：单声源移动、IMU 旋转、设备失联、过期事件，
外加跳时间线（供回放边界测试）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from echomeet.core.events import (
    AudioPayload,
    CameraPayload,
    CoordinateFrame,
    DeviceStatusPayload,
    DoaPayload,
    EventEnvelope,
    EventType,
    ImuPayload,
)
from echomeet.core.status import DeviceState, SourceMode
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc

_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "echomeet/scenario")

#: 默认有效期：方向估计 500ms、音频帧 200ms、姿态 1s（毫秒 -> 纳秒换算）。
TTL_DOA_NS = 500_000_000
TTL_AUDIO_NS = 200_000_000
TTL_IMU_NS = 1_000_000_000


@dataclass(frozen=True)
class ScenarioStep:
    """场景中的一个事件步骤。offset_ns 为距上一事件的虚拟间隔。"""

    event_type: EventType
    payload: object
    offset_ns: int
    ttl_ns: int | None = None
    coordinate_frame: CoordinateFrame = CoordinateFrame.ARRAY
    confidence: float | None = None
    calibration_id: str | None = None


@dataclass(frozen=True)
class Scenario:
    """一组确定性事件步骤。"""

    scenario_id: str
    steps: tuple[ScenarioStep, ...]


# --------------------------------------------------------------------------
# 夹具构建器
# --------------------------------------------------------------------------


def fixed_single_source(azimuth_deg: float = 30.0, frames: int = 5) -> Scenario:
    """固定角度单声源：若干连续的 DOA 估计 + 对应音频帧引用。"""
    steps: list[ScenarioStep] = []
    for i in range(frames):
        steps.append(
            ScenarioStep(
                event_type=EventType.AUDIO_FRAME,
                payload=AudioPayload(
                    buffer_id=f"sim-audio-{i:03d}",
                    channel_count=4,
                    sample_rate_hz=16000,
                    sample_count=1024,
                    channel_map_id="sim-4mic-square",
                ),
                offset_ns=32_000_000,  # ~31fps
                ttl_ns=TTL_AUDIO_NS,
            )
        )
        steps.append(
            ScenarioStep(
                event_type=EventType.DOA_ESTIMATE,
                payload=DoaPayload(
                    azimuth_deg=azimuth_deg,
                    valid=True,
                    algorithm="sim-gcc-phat/0-fixture",
                    reliability=0.9,
                ),
                offset_ns=1_000_000,
                ttl_ns=TTL_DOA_NS,
                coordinate_frame=CoordinateFrame.ARRAY,
                confidence=0.9,
                calibration_id="sim-calib-v0",
            )
        )
    return Scenario(scenario_id="fixed-single-source", steps=tuple(steps))


def moving_single_source(
    start_deg: float = -90.0,
    end_deg: float = 90.0,
    frames: int = 7,
) -> Scenario:
    """单声源从 start_deg 匀速移动到 end_deg（含边界角与 ±180 环绕样本）。"""
    angles = [start_deg + (end_deg - start_deg) * i / (frames - 1) for i in range(frames)]
    # 额外补充一个跨 ±180 边界的样本，覆盖角度环绕路径
    angles.append(179.0)
    angles.append(-179.0)
    steps = [
        ScenarioStep(
            event_type=EventType.DOA_ESTIMATE,
            payload=DoaPayload(
                azimuth_deg=a,
                valid=True,
                algorithm="sim-gcc-phat/0-fixture",
                reliability=0.8,
            ),
            offset_ns=100_000_000,  # 100ms/帧
            ttl_ns=TTL_DOA_NS,
            coordinate_frame=CoordinateFrame.ARRAY,
            confidence=0.8,
        )
        for a in angles
    ]
    return Scenario(scenario_id="moving-single-source", steps=tuple(steps))


def imu_rotation(total_yaw_deg: float = 90.0, samples: int = 6) -> Scenario:
    """头部绕 yaw 轴逐步转动（模拟转头），yaw 统一 wrap 到 [-180, 180)。"""
    steps: list[ScenarioStep] = []
    yaw = 0.0
    for i in range(samples):
        yaw += total_yaw_deg / samples
        steps.append(
            ScenarioStep(
                event_type=EventType.IMU_POSE,
                payload=ImuPayload(
                    roll_deg=0.0,
                    pitch_deg=0.0,
                    yaw_deg=yaw,
                    gyro_dps=(0.0, 0.0, total_yaw_deg / samples / 0.1),
                ),
                offset_ns=100_000_000,  # 10Hz
                ttl_ns=TTL_IMU_NS,
                coordinate_frame=CoordinateFrame.HEAD,
            )
        )
    return Scenario(scenario_id="imu-rotation", steps=tuple(steps))


def device_disconnect() -> Scenario:
    """设备失联：正常出流 -> 断开 -> 错误 -> 恢复探测。"""
    transitions = [
        (DeviceState.STREAMING.value, "模拟：四麦板正常出流（simulated）"),
        (DeviceState.DISCONNECTED.value, "模拟：USB 断开（simulated）"),
        (DeviceState.ERROR.value, "模拟：读取超时（simulated）"),
        (DeviceState.DETECTED.value, "模拟：重新枚举到设备，能力未验证（simulated）"),
    ]
    steps = [
        ScenarioStep(
            event_type=EventType.DEVICE_STATUS,
            payload=DeviceStatusPayload(kind="audio", state=state, detail=detail),
            offset_ns=250_000_000,
            ttl_ns=None,  # 状态事件不过期
        )
        for state, detail in transitions
    ]
    return Scenario(scenario_id="device-disconnect", steps=tuple(steps))


def expired_events() -> Scenario:
    """过期事件：TTL 极短（1ms），发射后若时钟前进即过期，用于验证总线拒绝。"""
    steps = [
        ScenarioStep(
            event_type=EventType.DOA_ESTIMATE,
            payload=DoaPayload(
                azimuth_deg=10.0,
                valid=True,
                algorithm="sim-gcc-phat/0-fixture",
            ),
            offset_ns=10_000_000,
            ttl_ns=1_000_000,  # 1ms
        ),
        ScenarioStep(
            event_type=EventType.DOA_ESTIMATE,
            payload=DoaPayload(
                azimuth_deg=20.0,
                valid=True,
                algorithm="sim-gcc-phat/0-fixture",
            ),
            offset_ns=50_000_000,
            ttl_ns=1_000_000,
        ),
    ]
    return Scenario(scenario_id="expired-events", steps=tuple(steps))


def time_jump() -> Scenario:
    """跳时间线：正常事件之间出现 5s 与 60s 的空档（回放跳转边界用例）。"""
    steps = [
        ScenarioStep(
            event_type=EventType.DOA_ESTIMATE,
            payload=DoaPayload(azimuth_deg=0.0, valid=True, algorithm="sim-gcc-phat/0-fixture"),
            offset_ns=100_000_000,
            ttl_ns=TTL_DOA_NS,
        ),
        ScenarioStep(
            event_type=EventType.DOA_ESTIMATE,
            payload=DoaPayload(azimuth_deg=45.0, valid=True, algorithm="sim-gcc-phat/0-fixture"),
            offset_ns=5_000_000_000,  # 5s 空档
            ttl_ns=TTL_DOA_NS,
        ),
        ScenarioStep(
            event_type=EventType.DOA_ESTIMATE,
            payload=DoaPayload(azimuth_deg=-45.0, valid=True, algorithm="sim-gcc-phat/0-fixture"),
            offset_ns=60_000_000_000,  # 60s 空档
            ttl_ns=TTL_DOA_NS,
        ),
    ]
    return Scenario(scenario_id="time-jump", steps=tuple(steps))


def demo_stream() -> Scenario:
    """双窗口演示流：音频帧 + IMU + DOA + 相机帧引用交替出现。"""
    steps: list[ScenarioStep] = []
    for i in range(10):
        steps.append(
            ScenarioStep(
                event_type=EventType.AUDIO_FRAME,
                payload=AudioPayload(
                    buffer_id=f"sim-audio-{i:03d}",
                    channel_count=4,
                    sample_rate_hz=16000,
                    sample_count=1024,
                    channel_map_id="sim-4mic-square",
                ),
                offset_ns=100_000_000,
                ttl_ns=TTL_AUDIO_NS,
            )
        )
        steps.append(
            ScenarioStep(
                event_type=EventType.IMU_POSE,
                payload=ImuPayload(roll_deg=0.0, pitch_deg=0.0, yaw_deg=i * 3.0),
                offset_ns=0,
                ttl_ns=TTL_IMU_NS,
                coordinate_frame=CoordinateFrame.HEAD,
            )
        )
        steps.append(
            ScenarioStep(
                event_type=EventType.DOA_ESTIMATE,
                payload=DoaPayload(
                    azimuth_deg=((i * 17.0) % 360) - 180,
                    valid=True,
                    algorithm="sim-gcc-phat/0-fixture",
                    reliability=0.75,
                ),
                offset_ns=0,
                ttl_ns=TTL_DOA_NS,
                confidence=0.75,
            )
        )
    steps.append(
        ScenarioStep(
            event_type=EventType.CAMERA_FRAME_REF,
            payload=CameraPayload(
                buffer_id="sim-cam-000",
                frame_index=0,
                width=1280,
                height=720,
            ),
            offset_ns=500_000_000,
            ttl_ns=None,
            coordinate_frame=CoordinateFrame.CAMERA,
        )
    )
    return Scenario(scenario_id="demo-stream", steps=tuple(steps))


# --------------------------------------------------------------------------
# 场景 -> 事件
# --------------------------------------------------------------------------


def scenario_event_id(scenario_id: str, index: int) -> str:
    """由 (scenario_id, index) 确定性派生 event_id。"""
    return str(uuid.uuid5(_NAMESPACE, f"{scenario_id}/{index}"))


def build_envelopes(
    scenario: Scenario,
    session_id: str,
    source_id: str,
    base_monotonic_ns: int | None = None,
    source_mode: SourceMode = SourceMode.SIMULATED,
) -> list[EventEnvelope]:
    """把场景步骤展开为完整事件列表（时间戳从 base 起累加 offset）。

    base_monotonic_ns 缺省取当前单调时钟；测试可显式传入固定值。
    """
    base = base_monotonic_ns if base_monotonic_ns is not None else now_monotonic_ns()
    utc = now_utc()
    envelopes: list[EventEnvelope] = []
    t = base
    for index, step in enumerate(scenario.steps):
        t += step.offset_ns
        envelopes.append(
            EventEnvelope(
                event_id=scenario_event_id(scenario.scenario_id, index),
                session_id=session_id,
                sequence=index,
                event_type=step.event_type,
                source_mode=source_mode,
                source_id=source_id,
                monotonic_ns=t,
                time_domain=TimeDomain.HOST_MONOTONIC,
                utc=utc,
                coordinate_frame=step.coordinate_frame,
                calibration_id=step.calibration_id,
                confidence=step.confidence,
                expires_monotonic_ns=(t + step.ttl_ns) if step.ttl_ns is not None else None,
                payload=step.payload,
            )
        )
    return envelopes
