"""设备状态/源模式语义测试：确保无硬件时不产生"可用/通过"状态。"""

import dataclasses

import pytest

from echomeet.core.status import DeviceReport, DeviceState, SourceMode


def test_source_mode_values():
    assert SourceMode.LIVE.value == "live"
    assert SourceMode.REPLAY.value == "replay"
    assert SourceMode.SIMULATED.value == "simulated"


@pytest.mark.parametrize(
    "state",
    [DeviceState.NOT_FOUND, DeviceState.DISCONNECTED],
)
def test_not_connected_display(state):
    report = DeviceReport(kind="audio", device_id="x", state=state)
    assert report.display_status == "NOT_CONNECTED"


def test_not_verified_display():
    report = DeviceReport(kind="camera", device_id="cam-0", state=DeviceState.NOT_VERIFIED)
    assert report.display_status == "NOT_VERIFIED"


@pytest.mark.parametrize(
    "state",
    [
        DeviceState.NOT_FOUND,
        DeviceState.DETECTED,
        DeviceState.NOT_VERIFIED,
        DeviceState.DISCONNECTED,
        DeviceState.ERROR,
        DeviceState.CONFIGURING,
    ],
)
def test_unverified_states_not_usable(state):
    report = DeviceReport(kind="audio", device_id="x", state=state)
    assert report.is_usable is False


def test_detected_is_not_capability_verification():
    report = DeviceReport(
        kind="audio",
        device_id="x",
        state=DeviceState.DETECTED,
        capabilities={"raw_channels_verified": False},
    )
    assert report.is_usable is False
    assert report.capabilities["raw_channels_verified"] is False


def test_report_is_frozen():
    report = DeviceReport(kind="audio", device_id="x", state=DeviceState.NOT_FOUND)
    with pytest.raises(dataclasses.FrozenInstanceError):
        report.state = DeviceState.READY  # type: ignore[misc]