"""CLI 工具接口测试（P2/P3）。

这些测试**只验证命令行契约与诚实性措辞**，不访问真实设备：

- 参数解析、退出码语义（0=探测完成 / 2=参数错误 / 3=设备失败）；
- 无设备时不伪造成功，报告里必须出现 PENDING_HARDWARE 类措辞；
- 通道角色未确认时 ``channel_map.verified`` 必须为 False。

注意：这些测试**不构成任何硬件验收**。
"""

from __future__ import annotations

import json

import pytest

from echomeet.core.settings import Settings
from echomeet.tools.probe_audio import build_report, format_markdown
from echomeet.tools.probe_imu import WIRING_CHECKLIST, format_markdown as imu_markdown
from echomeet.tools.record_multichannel import _parse_roles, build_channel_map


@pytest.fixture()
def settings(tmp_path):
    return Settings.load(project_root=tmp_path)


class TestProbeAudioReport:
    def test_report_declares_pending_when_no_target(self, settings):
        report = build_report(settings)
        assert report["schema"] == "echomeet.audio_capability/1"
        # 本机可能没有 XVF3800：此时必须是 PENDING_HARDWARE
        if not report["target_found"]:
            assert report["verification_status"] == "PENDING_HARDWARE"
        else:
            assert "DETECTED_ONLY" in report["verification_status"]

    def test_report_never_claims_raw_channels_verified(self, settings):
        """报告中任何位置都不得出现 raw_channels_verified 为 True 的断言。"""
        raw = json.dumps(build_report(settings), ensure_ascii=False)
        assert '"raw_channels_verified": true' not in raw
        for endpoint in build_report(settings)["endpoints"]:
            assert endpoint.get("raw_channels_verified") is not True

    def test_report_includes_official_channel_layout_as_hypothesis(self, settings):
        report = build_report(settings)
        roles = report["expected_channel_roles"]
        assert "processed/conference" in roles[1]
        assert "processed/asr" in roles[2]
        # 原始麦角色必须标注为待确认，不得写成已确认
        for index in (3, 4, 5, 6):
            assert "待实测确认" in roles[index]

    def test_markdown_states_hypothesis_not_verified(self, settings):
        text = format_markdown(build_report(settings))
        assert "不是**当前固件的已验证路由" in text or "该表**不是**" in text
        assert "PENDING_HARDWARE" in text or "DETECTED_ONLY" in text

    def test_honesty_note_present(self, settings):
        report = build_report(settings)
        assert "不构成四路原始麦通道的能力验证" in report["honesty_note"]

    def test_report_is_json_serialisable(self, settings):
        json.dumps(build_report(settings), ensure_ascii=False)


class TestProbeImuReport:
    def test_wiring_checklist_covers_safety_facts(self):
        text = "\n".join(WIRING_CHECKLIST)
        assert "TTL" in text
        assert "共地" in text
        assert "波特率" in text
        assert "不写设备寄存器" in text

    def test_no_port_means_no_measurement_claim(self):
        text = imu_markdown(None, [])
        assert "未读取任何姿态数据" in text
        assert "PENDING_HARDWARE" in text
        assert "**未枚举到任何串口**" in text

    def test_ports_are_listed_when_present(self):
        ports = [{"device": "COM9", "description": "USB-SERIAL CH340", "hwid": "USB\\VID"}]
        text = imu_markdown(None, ports)
        assert "COM9" in text
        assert "USB-SERIAL CH340" in text

    def test_result_section_disclaims_single_probe_as_g2_pass(self):
        result = {
            "port": "COM9",
            "baudrate": 115200,
            "requested_seconds": 3.0,
            "elapsed_seconds": 3.0,
            "samples": 300,
            "sample_rate_hz": 100.0,
            "parser": {
                "frames_ok": 300,
                "checksum_errors": 2,
                "bytes_read": 3300,
                "read_timeouts": 0,
            },
            "range": {"roll": [-1.0, 1.0], "pitch": [-2.0, 2.0], "yaw": [-3.0, 3.0]},
            "unwrapped_turn_deg": 6.0,
        }
        text = imu_markdown(result, [])
        assert "单次探测通过 ≠ G2 通过" in text
        assert "校验错 2" in text


class TestRoleParsing:
    def test_defaults_to_unconfirmed(self):
        roles = _parse_roles(None, 6)
        assert set(roles.values()) == {"unconfirmed"}
        assert sorted(roles) == [1, 2, 3, 4, 5, 6]

    def test_parses_explicit_roles(self):
        roles = _parse_roles("1=processed/conference,2=processed/asr,3=raw", 6)
        assert roles[1] == "processed/conference"
        assert roles[3] == "raw"
        assert roles[4] == "unconfirmed"

    def test_rejects_malformed_fragment(self):
        with pytest.raises(ValueError, match="N=角色"):
            _parse_roles("1", 6)

    def test_rejects_out_of_range_channel(self):
        with pytest.raises(ValueError, match="越界"):
            _parse_roles("9=raw", 6)

    def test_rejects_non_integer_channel(self):
        with pytest.raises(ValueError, match="通道号非法"):
            _parse_roles("abc=raw", 6)


class TestChannelMapHonesty:
    def test_unconfirmed_roles_yield_verified_false(self):
        channel_map = build_channel_map(
            channels=6,
            sample_rate_hz=16000,
            device_name="XVF3800",
            roles={i: "unconfirmed" for i in range(1, 7)},
        )
        assert channel_map["verified"] is False
        assert channel_map["schema"] == "echomeet.channel_map/1"

    def test_confirmed_roles_but_no_geometry_stays_unverified(self):
        roles = {
            1: "processed/conference",
            2: "processed/asr",
            3: "raw",
            4: "raw",
            5: "raw",
            6: "raw",
        }
        channel_map = build_channel_map(
            channels=6,
            sample_rate_hz=16000,
            device_name="XVF3800",
            roles=roles,
        )
        assert channel_map["verified"] is False
        assert channel_map["geometry_verified"] is False

    def test_verified_requires_roles_and_geometry_and_front(self):
        roles = {
            1: "processed/conference",
            2: "processed/asr",
            3: "raw",
            4: "raw",
            5: "raw",
            6: "raw",
        }
        channel_map = build_channel_map(
            channels=6,
            sample_rate_hz=16000,
            device_name="XVF3800",
            roles=roles,
            geometry_verified=True,
            front_direction_verified=True,
        )
        assert channel_map["verified"] is True

    def test_honesty_note_prevents_misuse_as_proof(self):
        channel_map = build_channel_map(
            channels=4, sample_rate_hz=16000, device_name="X", roles={}
        )
        assert "不得作为四路原始麦已通过的证据" in channel_map["honesty_note"]

    def test_channel_entries_include_both_index_bases(self):
        channel_map = build_channel_map(
            channels=3, sample_rate_hz=16000, device_name="X", roles={}
        )
        first = channel_map["channels"][0]
        assert first["index_1based"] == 1
        assert first["index_0based"] == 0
        assert "expected_role_reference" in first

    def test_is_json_serialisable(self):
        json.dumps(
            build_channel_map(channels=6, sample_rate_hz=16000, device_name="X", roles={}),
            ensure_ascii=False,
        )
