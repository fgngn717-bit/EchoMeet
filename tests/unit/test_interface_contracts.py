"""预留接口契约测试（P1 收尾）。

验证三点：
1. 全部接口可导入（签名稳定，后续阶段直接实现 ABC）；
2. 占位实现显式抛错（无任何"可用"的假实现路径）；
3. StubBufferRegistry（唯一的真实现）语义正确。
"""

from __future__ import annotations

import pytest

from echomeet.accounts import AccountStore, Role, StubAccountStore
from echomeet.algorithms.doa import ArrayGeometry, DoaEstimator, StubDoaEstimator
from echomeet.algorithms.motion import StubHeadMotionCompensator
from echomeet.core.errors import DeviceError, EchoMeetError
from echomeet.devices.audio import StubAudioCapture, StubMultichannelRecorder
from echomeet.devices.camera import StubCameraStream
from echomeet.devices.imu import StubImuStream, StubWitFrameParser
from echomeet.experiments import StubExperimentRepository
from echomeet.sources import StubBufferRegistry


def _stub_raises_phase(exc: EchoMeetError, phase: str) -> None:
    """占位实现的报错必须写明所属阶段，防止误判为可用。"""
    assert phase in str(exc)


class TestDeviceStubsRefuse:
    def test_audio_capture_open_refuses(self):
        from echomeet.core.settings import AudioSettings

        with pytest.raises(DeviceError) as e:
            StubAudioCapture().open(AudioSettings())
        _stub_raises_phase(e.value, "P2")

    def test_multichannel_recorder_refuses(self):
        with pytest.raises(DeviceError) as e:
            StubMultichannelRecorder().record(seconds=1.0)
        _stub_raises_phase(e.value, "P2")

    def test_imu_stream_open_refuses(self):
        from echomeet.core.settings import ImuSettings

        with pytest.raises(DeviceError) as e:
            StubImuStream().open(ImuSettings())
        _stub_raises_phase(e.value, "P3")

    def test_wit_parser_refuses(self):
        with pytest.raises(DeviceError) as e:
            StubWitFrameParser().feed(b"\x55")
        _stub_raises_phase(e.value, "P3")

    def test_camera_stream_refuses(self):
        from echomeet.core.settings import CameraSettings

        with pytest.raises(DeviceError) as e:
            StubCameraStream().open(CameraSettings())
        _stub_raises_phase(e.value, "P5")

    def test_doa_estimator_refuses(self):
        with pytest.raises(DeviceError) as e:
            StubDoaEstimator().estimate(None, 0)
        _stub_raises_phase(e.value, "P4")

    def test_head_compensator_refuses(self):
        with pytest.raises(DeviceError) as e:
            StubHeadMotionCompensator().compensate(0.0, 0)
        _stub_raises_phase(e.value, "P4")


class TestExperimentAndAccountStubs:
    def test_experiment_repository_refuses(self):
        from echomeet.experiments import ExperimentError

        with pytest.raises(ExperimentError):
            StubExperimentRepository().create_experiment("simulated")

    def test_account_store_refuses(self):
        from echomeet.accounts import AccountError

        with pytest.raises(AccountError):
            StubAccountStore().initialize_admin("admin", "pw")
        assert StubAccountStore().has_admin() is False

    def test_roles_defined(self):
        assert {r.value for r in Role} == {"admin", "member"}


class TestBufferRegistry:
    def test_put_get_roundtrip(self):
        reg = StubBufferRegistry()
        data = [[0.1, 0.2], [0.3, 0.4]]
        bid = reg.put(data)
        assert reg.get(bid) is data

    def test_missing_id_raises_keyerror(self):
        reg = StubBufferRegistry()
        with pytest.raises(KeyError):
            reg.get("no-such-id")

    def test_unique_ids(self):
        reg = StubBufferRegistry()
        ids = {reg.put(i) for i in range(100)}
        assert len(ids) == 100

    def test_release_and_stats(self):
        reg = StubBufferRegistry()
        bid = reg.put(b"x")
        reg.release(bid)
        with pytest.raises(KeyError):
            reg.get(bid)
        assert reg.stats()["count"] == 0


class TestArrayGeometry:
    def test_geometry_shape(self):
        geom = ArrayGeometry(
            calibration_id="sim-calib-v0",
            positions=((0.0, 0.0, 0.0), (0.04, 0.0, 0.0), (0.0, 0.04, 0.0), (0.04, 0.04, 0.0)),
            channel_map_id="sim-4mic-square",
        )
        assert geom.mic_count == 4


class TestAbcsAreStable:
    """后续阶段实现的入口签名必须存在（防误删接口）。"""

    def test_doa_abc_methods(self):
        assert {"estimate", "configure"} <= set(dir(DoaEstimator))

    def test_account_abc_methods(self):
        assert {"initialize_admin", "verify", "has_admin"} <= set(dir(AccountStore))
