"""WIT 协议帧级解码测试（P3/G2）。

所有断言基于官方协议规格（WIT Standard Communication Protocol）：
- 11 字节固定帧、0x55 前导、加法校验（低 8 位）；
- 0x53 角度：``((H<<8)|L)/32768*180``；
- 0x52 角速度：``((H<<8)|L)/32768*2000``；
- 0x51 加速度：``((H<<8)|L)/32768*16``，温度 ``/100``。

这些测试不依赖任何硬件。
"""

from __future__ import annotations

import pytest

from echomeet.devices.imu.protocol import (
    ACCEL_SCALE,
    ANGLE_SCALE,
    COMMAND_HEADER,
    FRAME_LENGTH,
    GYRO_SCALE,
    HEADER,
    FrameType,
    build_accel_frame,
    build_angle_frame,
    build_command,
    build_frame,
    build_gyro_frame,
    compute_checksum,
    decode_accel,
    decode_angle,
    decode_frame,
    decode_gyro,
    verify_checksum,
)


class TestFrameLayout:
    def test_angle_frame_is_11_bytes_with_header(self):
        frame = build_angle_frame(0.0, 0.0, 0.0)
        assert len(frame) == FRAME_LENGTH == 11
        assert frame[0] == HEADER == 0x55
        assert frame[1] == FrameType.ANGLE == 0x53

    def test_checksum_matches_official_addition_rule(self):
        frame = build_angle_frame(10.0, -5.0, 30.0)
        expected = sum(frame[:10]) & 0xFF
        assert frame[10] == expected
        assert verify_checksum(frame) is True

    def test_comment_text_includes_sum_formula_documentation(self):
        """校验和公式在代码中有文档，避免后续误改为 CRC16。"""
        assert compute_checksum(build_angle_frame(1, 1, 1)) == sum(
            build_angle_frame(1, 1, 1)[:10]
        ) & 0xFF

    def test_wrong_length_rejected(self):
        with pytest.raises(ValueError, match="字节"):
            compute_checksum(b"\x55\x53")

    def test_non_header_rejected(self):
        with pytest.raises(ValueError, match="0x55"):
            compute_checksum(b"\x54" + b"\x00" * 9)

    def test_verify_rejects_short_or_wrong_header(self):
        assert verify_checksum(b"\x55\x53") is False
        assert verify_checksum(b"\x00" + b"\x00" * 10) is False

    def test_build_frame_requires_8_data_bytes(self):
        with pytest.raises(ValueError, match="8 字节"):
            build_frame(FrameType.ANGLE, b"\x00" * 7)


class TestAngleDecode:
    @pytest.mark.parametrize(
        "roll,pitch,yaw",
        [
            (0.0, 0.0, 0.0),
            (90.0, 0.0, 0.0),
            (-90.0, 45.0, -179.0),
            (1.5, -2.5, 90.0),
            (33.3, -66.6, 179.9),
        ],
    )
    def test_angle_roundtrip_within_quantisation(self, roll, pitch, yaw):
        decoded = decode_angle(build_angle_frame(roll, pitch, yaw))
        # 量化步长为 180/32768 ≈ 0.0055°
        tolerance = ANGLE_SCALE * 1.01
        assert decoded.roll_deg == pytest.approx(roll, abs=tolerance)
        assert decoded.pitch_deg == pytest.approx(pitch, abs=tolerance)
        assert decoded.yaw_deg == pytest.approx(yaw, abs=tolerance)

    def test_yaw_wrapped_property_maps_to_half_open_range(self):
        # 设备编码为有符号 16 位：+180.0 无法精确表示（上限 32767→179.9945°）；
        # -180.0 可以精确表示（-32768→-180.0）。wrap 后必须落在 [-180, 180)。
        decoded_pos = decode_angle(build_angle_frame(0.0, 0.0, 180.0))
        assert -180.0 <= decoded_pos.yaw_wrapped_deg < 180.0
        decoded_neg = decode_angle(build_angle_frame(0.0, 0.0, -180.0))
        assert decoded_neg.yaw_deg == -180.0
        assert decoded_neg.yaw_wrapped_deg == -180.0

    def test_version_field_decoded_as_unsigned(self):
        decoded = decode_angle(build_angle_frame(0, 0, 0, version=0x1234))
        assert decoded.version == 0x1234

    def test_rejects_gyro_frame(self):
        with pytest.raises(ValueError, match="0x53"):
            decode_angle(build_gyro_frame(1, 2, 3))

    def test_rejects_wrong_length(self):
        with pytest.raises(ValueError):
            decode_angle(b"\x55\x53" + b"\x00" * 5)


class TestGyroDecode:
    @pytest.mark.parametrize("wx,wy,wz", [(0.0, 0.0, 0.0), (100.0, -250.0, 1999.0)])
    def test_gyro_roundtrip(self, wx, wy, wz):
        decoded = decode_gyro(build_gyro_frame(wx, wy, wz))
        tolerance = GYRO_SCALE * 1.01
        assert decoded.wx_dps == pytest.approx(wx, abs=tolerance)
        assert decoded.wy_dps == pytest.approx(wy, abs=tolerance)
        assert decoded.wz_dps == pytest.approx(wz, abs=tolerance)

    def test_voltage_reported_as_none_not_fabricated(self):
        """官方说明非蓝牙产品电压无效：实现返回 None 而不是编造数值。"""
        assert decode_gyro(build_gyro_frame(0, 0, 0, voltage_raw=3700)).voltage is None

    def test_rejects_angle_frame(self):
        with pytest.raises(ValueError, match="0x52"):
            decode_gyro(build_angle_frame(0, 0, 0))


class TestAccelDecode:
    def test_accel_roundtrip_and_temperature(self):
        decoded = decode_accel(build_accel_frame(0.5, -1.0, 0.98, temperature_c=26.5))
        tolerance = ACCEL_SCALE * 1.01
        assert decoded.ax_g == pytest.approx(0.5, abs=tolerance)
        assert decoded.ay_g == pytest.approx(-1.0, abs=tolerance)
        assert decoded.az_g == pytest.approx(0.98, abs=tolerance)
        assert decoded.temperature_c == pytest.approx(26.5, abs=0.01)


class TestDecodeFrameDispatch:
    def test_dispatch_by_type(self):
        assert decode_frame(build_angle_frame(0, 0, 10)).is_angle
        assert decode_frame(build_gyro_frame(0, 0, 0)).is_gyro
        assert decode_frame(build_accel_frame(0, 0, 1)).is_accel

    def test_unknown_type_accepted_but_without_payload(self):
        """未识别帧类型只要校验通过就是合法帧，payload 为 None（不崩、不猜）。"""
        frame = build_frame(0x5A, b"\x01\x02\x03\x04\x05\x06\x07\x08")
        decoded = decode_frame(frame)
        assert decoded.frame_type == 0x5A
        assert decoded.payload is None
        assert decoded.is_angle is False


class TestCommandFrame:
    def test_command_layout_is_5_bytes(self):
        cmd = build_command(0x01, 0x0004)
        assert len(cmd) == 5
        assert cmd[:2] == COMMAND_HEADER == b"\xff\xaa"
        assert cmd[2] == 0x01
        assert cmd[3:5] == b"\x04\x00"

    def test_command_rejects_out_of_range(self):
        with pytest.raises(ValueError, match="寄存器地址"):
            build_command(0x100, 0)
        with pytest.raises(ValueError, match="寄存器值"):
            build_command(0x01, 0x1_0000)
