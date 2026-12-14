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


def test_camera_probe_p5_reports_by_real_enumeration():
    """P5 起摄像头真正枚举：状态必须与"是否真的读到帧"自洽。

    本测试不预设本机有没有摄像头（两种情况都合法），只约束
    "能力声明与状态一致"这一诚实性硬约束。
    """
    report = CameraProbe(CameraSettings(index=0)).probe()
    assert report.state is not DeviceState.STREAMING, "探测阶段不得进入流式状态"
    verified = report.capabilities.get("preview_verified") is True
    if verified:
        # 只有真正读到帧才允许 READY/usable
        assert report.state is DeviceState.READY
        assert report.is_usable is True
    else:
        assert report.state in {
            DeviceState.NOT_FOUND,
            DeviceState.ERROR,
            DeviceState.NOT_VERIFIED,
        }
        assert report.is_usable is False