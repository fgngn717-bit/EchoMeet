"""JSON Schema 与事件序列化的一致性测试（P1）。

校验 ``schemas/event_envelope.schema.json`` 与
``EventEnvelope.to_dict`` 输出互洽，避免文档化 schema 与代码漂移。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

jsonschema = pytest.importorskip("jsonschema")

from echomeet.core.events import (  # noqa: E402
    AudioPayload,
    CameraPayload,
    CoordinateFrame,
    DeviceStatusPayload,
    DoaPayload,
    EventEnvelope,
    EventType,
    ImuPayload,
)
from echomeet.core.status import SourceMode  # noqa: E402
from echomeet.core.protocol import EVENT_SCHEMA_VERSION  # noqa: E402
from echomeet.sources.scenarios import build_envelopes, demo_stream  # noqa: E402

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "event_envelope.schema.json"


@pytest.fixture(scope="module")
def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _all_payload_examples() -> list[EventEnvelope]:
    base = dict(
        event_id="evt-schema",
        session_id="sess-schema",
        source_mode=SourceMode.SIMULATED,
        source_id="sim:schema",
        monotonic_ns=1_000_000_000,
        confidence=0.5,
    )
    return [
        EventEnvelope(
            sequence=0,
            event_type=EventType.AUDIO_FRAME,
            payload=AudioPayload(
                buffer_id="b", channel_count=4, sample_rate_hz=16000, sample_count=1024
            ),
            **base,
        ),
        EventEnvelope(
            sequence=1,
            event_type=EventType.IMU_POSE,
            payload=ImuPayload(roll_deg=1, pitch_deg=-2, yaw_deg=3, gyro_dps=(0.1, 0.2, 0.3)),
            coordinate_frame=CoordinateFrame.HEAD,
            **base,
        ),
        EventEnvelope(
            sequence=2,
            event_type=EventType.CAMERA_FRAME_REF,
            payload=CameraPayload(buffer_id="c", frame_index=7, width=1280, height=720),
            coordinate_frame=CoordinateFrame.CAMERA,
            **base,
        ),
        EventEnvelope(
            sequence=3,
            event_type=EventType.DOA_ESTIMATE,
            payload=DoaPayload(
                azimuth_deg=-45.0, valid=True, algorithm="gcc-phat/0.1", reliability=0.9
            ),
            expires_monotonic_ns=1_000_500_000,
            **base,
        ),
        EventEnvelope(
            sequence=4,
            event_type=EventType.DEVICE_STATUS,
            payload=DeviceStatusPayload(kind="audio", state="DISCONNECTED", detail="模拟"),
            **base,
        ),
    ]


def test_schema_file_exists_and_version_matches():
    assert SCHEMA_PATH.exists()
    data = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert data["properties"]["schema_version"]["const"] == EVENT_SCHEMA_VERSION


def test_all_event_types_validate(schema):
    for env in _all_payload_examples():
        jsonschema.validate(env.to_dict(), schema)


def test_fixture_envelopes_validate(schema):
    envs = build_envelopes(demo_stream(), "sess", "sim:t", base_monotonic_ns=1_000_000_000)
    for env in envs:
        jsonschema.validate(env.to_dict(), schema)


def test_invalid_event_rejected_by_schema(schema):
    bad = _all_payload_examples()[0].to_dict()
    bad["source_mode"] = "telemetry"  # 非法枚举
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, schema)
