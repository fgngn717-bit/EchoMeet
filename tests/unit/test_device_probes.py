"""无硬件环境下的设备探测诚实性测试。

这些测试在真实机器上执行真实枚举，但只断言"状态语义诚实"，
不断言具体硬件存在；任何情况下都不允许出现 READY/STREAMING。
"""

from echomeet.core.settings import AudioSettings, CameraSettings, ImuSettings
from echomeet.core.status import DeviceReport, DeviceState
from echomeet.devices.audio.probe import AudioProbe
from echomeet.devices.base import DeviceProbe
from echomeet.devices.camera.probe import CameraProbe
from echomeet.devices.imu.probe import ImuProbe

_FORBIDDEN = {DeviceState.READY, DeviceState.STREAMING}


def test_probes_satisfy_protocol():
    for probe in (AudioProbe(AudioSettings()), ImuProbe(ImuSettings()), CameraProbe(CameraSettings())):
        assert isinstance(probe, DeviceProbe)


def test_audio_probe_honest():
    report = AudioProbe(AudioSettings()).probe()
    assert isinstance(report, DeviceReport)
    assert report.kind == "audio"
    assert report.state not in _FORBIDDEN
    assert report.capabilities.get("raw_channels_verified") is False
    assert report.is_usable is False


def test_imu_probe_unconfigured_is_not_found():
    report = ImuProbe(ImuSettings(port="")).probe()
    assert report.state in {DeviceState.NOT_FOUND, DeviceState.ERROR}
    assert report.state not in _FORBIDDEN
    assert report.capabilities.get("pose_stream_verified") is False


def test_imu_probe_fake_port_not_detected():
    report = ImuProbe(ImuSettings(port="COM999")).probe()
    assert report.state in {DeviceState.NOT_FOUND, DeviceState.ERROR}


def test_camera_probe_p0_not_verified():
    report = CameraProbe(CameraSettings(index=0)).probe()
    assert report.state is DeviceState.NOT_VERIFIED
    assert report.display_status == "NOT_VERIFIED"
    assert report.is_usable is False