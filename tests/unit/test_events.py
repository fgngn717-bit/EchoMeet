"""事件合同校验测试（P1）：字段规则、序列化、版本拒绝、角度环绕。"""

from __future__ import annotations

import pytest

from echomeet.core.angles import circular_distance, wrap180
from echomeet.core.errors import ProtocolError, ProtocolVersionError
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
from echomeet.core.status import SourceMode


def make_envelope(**overrides) -> EventEnvelope:
    """构造一个合法 DOA 事件，允许覆盖任意字段。"""
    base = dict(
        event_id="evt-0001",
        session_id="sess-0001",
        sequence=0,
        event_type=EventType.DOA_ESTIMATE,
        source_mode=SourceMode.SIMULATED,
        source_id="sim:test",
        monotonic_ns=1_000_000_000,
        payload=DoaPayload(azimuth_deg=30.0, valid=True, algorithm="test/1"),
        coordinate_frame=CoordinateFrame.ARRAY,
    )
    base.update(overrides)
    return EventEnvelope(**base)


class TestPayloadValidation:
    def test_audio_payload_positive_counts(self):
        with pytest.raises(ProtocolError):
            AudioPayload(buffer_id="b", channel_count=0, sample_rate_hz=16000, sample_count=1024)

    def test_imu_yaw_wrapped(self):
        pose = ImuPayload(roll_deg=0, pitch_deg=0, yaw_deg=190.0)
        assert pose.yaw_deg == -170.0

    def test_imu_roll_out_of_range(self):
        with pytest.raises(ProtocolError):
            ImuPayload(roll_deg=120.0, pitch_deg=0, yaw_deg=0)

    def test_doa_reliability_range(self):
        with pytest.raises(ProtocolError):
            DoaPayload(azimuth_deg=0, valid=True, algorithm="a", reliability=1.5)

    def test_doa_azimuth_wrapped(self):
        assert DoaPayload(azimuth_deg=270.0, valid=True, algorithm="a").azimuth_deg == -90.0

    def test_camera_payload_requires_buffer(self):
        with pytest.raises(ProtocolError):
            CameraPayload(buffer_id="", frame_index=0, width=640, height=480)

    def test_device_status_requires_fields(self):
        with pytest.raises(ProtocolError):
            DeviceStatusPayload(kind="", state="OK")


class TestEnvelopeValidation:
    def test_valid_doa_envelope(self):
        env = make_envelope()
        assert env.origin is not None
        assert env.origin.mode is SourceMode.SIMULATED
        assert env.origin.source_id == "sim:test"

    def test_schema_version_mismatch_rejected(self):
        with pytest.raises(ProtocolVersionError):
            make_envelope(schema_version="0.9-draft")

    def test_invalid_coordinate_frame_rejected(self):
        with pytest.raises(ProtocolError):
            make_envelope(coordinate_frame=CoordinateFrame.DISPLAY)

    def test_camera_frame_allowed_for_camera_frame_ref(self):
        env = EventEnvelope(
            event_id="e",
            session_id="s",
            sequence=0,
            event_type=EventType.CAMERA_FRAME_REF,
            source_mode=SourceMode.SIMULATED,
            source_id="sim:cam",
            monotonic_ns=1,
            payload=CameraPayload(buffer_id="b", frame_index=0, width=640, height=480),
            coordinate_frame=CoordinateFrame.CAMERA,
        )
        assert env.payload.width == 640

    def test_payload_type_mismatch_rejected(self):
        with pytest.raises(ProtocolError):
            make_envelope(payload=ImuPayload(roll_deg=0, pitch_deg=0, yaw_deg=0))

    def test_confidence_range(self):
        with pytest.raises(ProtocolError):
            make_envelope(confidence=2.0)

    def test_expiry_must_be_after_capture(self):
        with pytest.raises(ProtocolError):
            make_envelope(expires_monotonic_ns=1_000_000_000)

    def test_expiry_ok(self):
        env = make_envelope(expires_monotonic_ns=1_000_500_000)
        assert env.expires_monotonic_ns == 1_000_500_000


class TestSerialization:
    @pytest.mark.parametrize("mirror_angle", [None, 150.0])
    def test_round_trip(self, mirror_angle):
        env = make_envelope(
            confidence=0.8,
            expires_monotonic_ns=1_000_400_000,
            calibration_id="cal-1",
            payload=DoaPayload(30.0, True, "test/1", mirror_azimuth_array_deg=mirror_angle),
        )
        data = env.to_dict()
        if mirror_angle is None:
            assert "mirror_azimuth_array_deg" not in data["payload"]
        restored = EventEnvelope.from_dict(data)
        assert restored.event_id == env.event_id
        assert restored.sequence == env.sequence
        assert restored.event_type is env.event_type
        assert restored.payload == env.payload
        assert restored.origin == env.origin

    def test_from_dict_rejects_unknown_schema(self):
        data = make_envelope().to_dict()
        data["schema_version"] = "2.0"
        with pytest.raises(ProtocolVersionError):
            EventEnvelope.from_dict(data)

    def test_from_dict_rejects_garbage(self):
        with pytest.raises(ProtocolError):
            EventEnvelope.from_dict({"event_type": "nonexistent"})


class TestAngles:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [(0.0, 0.0), (180.0, -180.0), (-180.0, -180.0), (360.0, 0.0), (-190.0, 170.0)],
    )
    def test_wrap180(self, raw, expected):
        assert wrap180(raw) == pytest.approx(expected)

    def test_circular_distance(self):
        assert circular_distance(170.0, -170.0) == pytest.approx(20.0)
        assert circular_distance(0.0, 180.0) == pytest.approx(180.0)
