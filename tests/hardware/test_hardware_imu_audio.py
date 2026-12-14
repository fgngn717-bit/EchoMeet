"""硬件测试（G1/G2）——默认不运行。

运行方式（设备真实接入后）::

    .venv\\Scripts\\python.exe -m pytest -m hardware -v

默认 pytest 配置为 ``-m 'not hardware'``，因此 CI/日常测试不会碰真实设备。

**纪律**：这些测试在设备未接入时必须 SKIP，而不是 PASS。
任何"通过"都必须有真实串口/音频端点作证。
"""

from __future__ import annotations

import os

import pytest

from echomeet.core.settings import ImuSettings, Settings

pytestmark = pytest.mark.hardware


def _imu_port() -> str:
    """从环境变量或配置读取 IMU 端口（CI 中通常为空）。"""
    port = os.environ.get("ECHOMEET_IMU_PORT", "").strip()
    if port:
        return port
    try:
        return Settings.load().imu.port.strip()
    except Exception:  # pragma: no cover - 配置缺失时视为未配置
        return ""


class TestImuHardwareG2:
    def test_serial_port_configured(self):
        """G2 前提：必须指定真实 COM 口。未配置 → SKIP（不是通过）。"""
        port = _imu_port()
        if not port:
            pytest.skip(
                "未配置 IMU 串口：请设置 ECHOMEET_IMU_PORT 或在 "
                "configs/default.toml 的 [devices.imu] port 填写。G2 保持 PENDING_HARDWARE。"
            )
        assert port.upper().startswith("COM"), f"端口名不像 Windows COM 口：{port}"

    def test_stream_yields_pose_frames(self):
        """G2：真实串口应能持续解析出 0x53 角度帧。"""
        port = _imu_port()
        if not port:
            pytest.skip("未配置 IMU 串口，G2 保持 PENDING_HARDWARE")

        from echomeet.devices.imu.serial_reader import Wt901cImuStream

        stream = Wt901cImuStream()
        try:
            stream.open(ImuSettings(port=port))
            samples = []
            for _ in range(400):
                sample = stream.read_sample(0.05)
                if sample is not None:
                    samples.append(sample)
                    if len(samples) >= 20:
                        break
            stats = stream.stats
        finally:
            stream.close()

        assert samples, (
            f"未解析到任何角度帧（正常帧 {stats.parser.frames_ok}，"
            f"校验错 {stats.parser.checksum_errors}，"
            f"读入字节 {stats.bytes_read}）。请核对波特率/接线/输出内容配置。"
        )
        for sample in samples:
            assert -180.0 <= sample.yaw_deg < 180.0
            assert -90.0 <= sample.roll_deg <= 90.0
            assert -90.0 <= sample.pitch_deg <= 90.0

    def test_port_released_after_close(self):
        """G2：关闭后必须能再次打开（验证串口被可靠释放）。"""
        port = _imu_port()
        if not port:
            pytest.skip("未配置 IMU 串口，G2 保持 PENDING_HARDWARE")

        from echomeet.devices.imu.serial_reader import Wt901cImuStream

        for attempt in range(2):
            stream = Wt901cImuStream()
            stream.open(ImuSettings(port=port))
            stream.close()
            assert stream.is_open is False, f"第 {attempt + 1} 次关闭后串口仍标记为打开"


class TestAudioHardwareG1:
    def test_raw_channel_capability_is_pending(self):
        """G1 状态说明：本测试**永远不应**自行把 G1 标为通过。

        它只在设备真实接入且用户手工确认通道映射后才应被扩展为实测断言。
        当前阶段以 SKIP 明确标注"G1 尚未实测"。
        """
        pytest.skip(
            "G1 需要真实 XVF3800 四路原始麦实测 + 固定方位声源确认通道顺序/阵列前向；"
            "在此之前 G1 保持 PENDING_HARDWARE。请使用 "
            "`python -m echomeet.tools.record_multichannel --seconds 5 --roles ...` "
            "采集证据后手工填写 docs/P2_验收记录.md。"
        )
