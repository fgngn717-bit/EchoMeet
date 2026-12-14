"""摄像头与视频源测试（P5/G4）。

分两类：
- **纯逻辑测试**（无硬件依赖）：全黑帧判定、枚举失败路径、视频源限速与
  丢帧统计、预录视频源打开失败、来源类型标签、诚实性（不落盘/不伪装）；
- **硬件测试**（标记 ``hardware``，默认不运行）：真实摄像头可读性。

诚实性要点：合成/构造的测试画面只用于**逻辑验证**，
绝不用于证明"实景可用"。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from echomeet.core.errors import DeviceError
from echomeet.devices.camera.device import (
    CameraDevice,
    is_frame_black,
)
from echomeet.devices.camera.probe import CameraProbe
from echomeet.devices.camera.device import enumerate_cameras
from echomeet.sources.video import (
    FileVideoSource,
    VideoSourceKind,
    VideoSourceStats,
)


def _frame(value: int = 0, size: tuple[int, int] = (32, 32)) -> np.ndarray:
    return np.full((size[0], size[1], 3), value, dtype=np.uint8)


def _noisy_frame(seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (48, 64, 3), dtype=np.uint8)


class TestBlackFrameDetection:
    def test_all_black_is_detected(self):
        assert is_frame_black(_frame(0)) is True
        assert is_frame_black(_frame(3)) is True

    def test_dark_but_varied_is_not_black(self):
        """均值低但有变化 → 不是全黑（不能误判真实暗画面）。"""
        rng = np.random.default_rng(7)
        frame = rng.integers(0, 12, (32, 32, 3), dtype=np.uint8)
        assert is_frame_black(frame) is False

    def test_normal_frame_is_not_black(self):
        assert is_frame_black(_noisy_frame()) is False

    def test_none_frame_is_black(self):
        assert is_frame_black(None) is True

    def test_empty_frame_is_black(self):
        assert is_frame_black(np.zeros((0, 0, 3), dtype=np.uint8)) is True


class TestEnumerationFailurePaths:
    def test_missing_opencv_returns_reason_not_crash(self, monkeypatch):
        """未安装 OpenCV 时返回原因文本，不是异常。"""
        monkeypatch.setattr(
            "echomeet.devices.camera.device._import_cv2", lambda: None
        )
        cameras, detail = enumerate_cameras(max_index=2)
        assert cameras == []
        assert "opencv" in detail.lower() or "未安装" in detail

    def test_no_camera_returns_not_connected(self, monkeypatch, tmp_path):
        """枚举不到设备 → NOT_FOUND，不是 READY。"""
        from echomeet.core.settings import CameraSettings

        class _FakeCv2:
            CAP_DSHOW = 700
            CAP_PROP_FRAME_WIDTH = 3
            CAP_PROP_FRAME_HEIGHT = 4
            CAP_PROP_FPS = 5

            class VideoCapture:  # noqa: N801 - 模拟 OpenCV API
                def __init__(self, *args, **kwargs) -> None:
                    pass

                def isOpened(self) -> bool:
                    return False

                def release(self) -> None:
                    pass

                def get(self, prop) -> float:
                    return 0.0

                def read(self):
                    return False, None

        monkeypatch.setattr(
            "echomeet.devices.camera.device._import_cv2", lambda: _FakeCv2
        )
        settings = CameraSettings(index=0)
        report = CameraProbe(settings, max_index=2).probe()
        assert report.state.value == "NOT_FOUND"
        assert report.capabilities.get("preview_verified") is False
        assert "未发现" in report.detail

    def test_unreadable_camera_reports_error_not_ready(self, monkeypatch):
        """设备在但读不到画面 → ERROR，绝不报 READY。"""
        from echomeet.core.settings import CameraSettings

        class _FakeCv2:
            CAP_DSHOW = 700
            CAP_PROP_FRAME_WIDTH = 3
            CAP_PROP_FRAME_HEIGHT = 4
            CAP_PROP_FPS = 5

            class VideoCapture:  # noqa: N801
                def __init__(self, *args, **kwargs) -> None:
                    pass

                def isOpened(self) -> bool:
                    return True

                def release(self) -> None:
                    pass

                def get(self, prop) -> float:
                    return 640.0

                def read(self):
                    return True, _frame(0)  # 全黑帧

        monkeypatch.setattr(
            "echomeet.devices.camera.device._import_cv2", lambda: _FakeCv2
        )
        settings = CameraSettings(index=0)
        report = CameraProbe(settings, max_index=1).probe()
        assert report.state.value == "ERROR"
        assert report.capabilities.get("preview_verified") is False


class TestCameraDeviceErrors:
    def test_read_before_open_raises(self):
        device = CameraDevice(index=0)
        with pytest.raises(DeviceError, match="未打开"):
            device.read()

    def test_open_without_opencv_raises_device_error(self, monkeypatch):
        monkeypatch.setattr(
            "echomeet.devices.camera.device._import_cv2", lambda: None
        )
        device = CameraDevice(index=0)
        with pytest.raises(DeviceError, match="opencv"):
            device.open()
        assert device.diagnostics.open_failures == 1

    def test_close_is_idempotent(self):
        device = CameraDevice(index=0)
        device.close()
        device.close()  # 第二次不应抛

    def test_diagnostics_describe(self):
        device = CameraDevice(index=0)
        assert "取帧" in device.diagnostics.describe()


class TestVideoSourceStats:
    def test_stats_fields(self):
        stats = VideoSourceStats()
        text = stats.describe()
        assert "采集" in text and "丢帧" in text

    def test_source_kind_labels(self):
        assert VideoSourceKind.CAMERA.label == "实时摄像头"
        assert "预录" in VideoSourceKind.FILE.label
        assert VideoSourceKind.NONE.label == "无画面"

    def test_file_source_missing_file_raises(self, tmp_path):
        """预录视频路径不存在 → 抛错，不静默用黑屏代替。"""
        source = FileVideoSource(str(tmp_path / "nope.mp4"))
        with pytest.raises(DeviceError, match="无法打开预录视频"):
            source.start()

    def test_file_source_without_opencv_raises(self, monkeypatch, tmp_path):
        monkeypatch.setattr("echomeet.sources.video._import_cv2", lambda: None)
        source = FileVideoSource(str(tmp_path / "x.mp4"))
        with pytest.raises(DeviceError, match="opencv"):
            source.start()


class TestSourceKindHonesty:
    """实景来源类型必须能被 UI 明确区分。"""

    def test_camera_source_kind(self):
        from echomeet.sources.video import CameraVideoSource

        source = CameraVideoSource(index=0)
        assert source.kind is VideoSourceKind.CAMERA

    def test_file_source_kind(self, tmp_path):
        source = FileVideoSource(str(tmp_path / "x.mp4"))
        assert source.kind is VideoSourceKind.FILE

    def test_file_and_camera_are_distinct(self, tmp_path):
        from echomeet.sources.video import CameraVideoSource

        assert FileVideoSource(str(tmp_path / "x.mp4")).kind is not CameraVideoSource(
            index=0
        ).kind


class TestRateLimiting:
    def test_target_fps_clamped_to_positive(self):
        from echomeet.sources.video import CameraVideoSource

        source = CameraVideoSource(index=0, target_fps=0.0)
        assert source.target_fps >= 1.0

    def test_set_frame_callback_stored(self):
        from echomeet.sources.video import CameraVideoSource

        source = CameraVideoSource(index=0)
        received = []
        source.set_frame_callback(lambda f, t: received.append(f))
        assert source._frame_callback is not None


class TestProbeReporting:
    def test_probe_returns_report_with_capabilities(self):
        from echomeet.core.settings import CameraSettings

        report = CameraProbe(CameraSettings(index=0), max_index=1).probe()
        assert report.kind == "camera"
        assert "preview_verified" in report.capabilities

    def test_probe_never_claims_verified_without_frame(self, monkeypatch):
        """关键诚实性约束：没有真实帧就不许 preview_verified=True。"""
        from echomeet.core.settings import CameraSettings

        class _FakeCv2:
            CAP_DSHOW = 700
            CAP_PROP_FRAME_WIDTH = 3
            CAP_PROP_FRAME_HEIGHT = 4
            CAP_PROP_FPS = 5

            class VideoCapture:  # noqa: N801
                def __init__(self, *args, **kwargs) -> None:
                    pass

                def isOpened(self) -> bool:
                    return False

                def release(self) -> None:
                    pass

                def get(self, prop) -> float:
                    return 0.0

                def read(self):
                    return False, None

        monkeypatch.setattr(
            "echomeet.devices.camera.device._import_cv2", lambda: _FakeCv2
        )
        report = CameraProbe(CameraSettings(index=0), max_index=1).probe()
        assert report.capabilities.get("preview_verified") is not True


@pytest.mark.hardware
class TestRealCamera:
    """真实摄像头硬件测试（默认不运行；无设备时必须 SKIP 而非 PASS）。"""

    def test_camera_is_readable(self):
        cameras, detail = enumerate_cameras(max_index=2)
        if not cameras:
            pytest.skip(f"无可读摄像头：{detail}")
        device = CameraDevice(index=cameras[0].index)
        device.open()
        try:
            result = device.read()
            assert result.ok is True
            assert result.width > 0 and result.height > 0
            assert not is_frame_black(result.frame)
        finally:
            device.close()

    def test_probe_reports_ready_when_readable(self):
        from echomeet.core.settings import CameraSettings

        cameras, _ = enumerate_cameras(max_index=2)
        if not cameras:
            pytest.skip("无可读摄像头")
        report = CameraProbe(CameraSettings(index=0), max_index=2).probe()
        assert report.state.value == "READY"
        assert report.capabilities.get("preview_verified") is True
