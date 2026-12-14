"""WIT 增量解析器健壮性测试（P3/G2）。

覆盖路线图 P3 明确要求的四种情况：正常、多包粘连、半包、坏校验，
外加断线/乱码噪声的恢复能力。

**这些测试全部使用合成字节流，不构成任何实机验收。**
"""

from __future__ import annotations

import pytest

from echomeet.devices.imu.parser import FrameRingBuffer, IncrementalWitFrameParser
from echomeet.devices.imu.protocol import (
    build_angle_frame,
    build_gyro_frame,
    verify_checksum,
)


def test_normal_frame_yields_one_sample():
    parser = IncrementalWitFrameParser()
    samples = parser.feed(build_angle_frame(1.0, 2.0, 3.0))
    assert len(samples) == 1
    assert samples[0].roll_deg == pytest.approx(1.0, abs=0.01)
    assert samples[0].pitch_deg == pytest.approx(2.0, abs=0.01)
    assert samples[0].yaw_deg == pytest.approx(3.0, abs=0.01)
    assert samples[0].frame_type == 0x53
    assert parser.stats().frames_ok == 1


def test_glued_frames_all_parsed_in_order():
    parser = IncrementalWitFrameParser()
    data = (
        build_angle_frame(0, 0, 10)
        + build_angle_frame(0, 0, 20)
        + build_angle_frame(0, 0, 30)
    )
    samples = parser.feed(data)
    assert [round(s.yaw_deg) for s in samples] == [10, 20, 30]
    assert parser.stats().frames_ok == 3


def test_partial_frame_is_buffered_until_complete():
    parser = IncrementalWitFrameParser()
    frame = build_angle_frame(0, 0, 45)
    # 前 5 字节：不足一帧，解析器应保留等待
    assert parser.feed(frame[:5]) == []
    assert parser.buffered_bytes == 5
    assert parser.stats().frames_ok == 0
    # 补齐剩余字节：应立即解析出完整帧
    samples = parser.feed(frame[5:])
    assert len(samples) == 1
    assert samples[0].yaw_deg == pytest.approx(45, abs=0.01)
    assert parser.buffered_bytes == 0


def test_corrupted_partial_frame_is_discarded_then_recovers():
    """半包期间混入噪声字节会破坏该帧——它必须被判废，且后续好帧仍能解析。

    这是正确的串口语义：帧内出现杂质时无法保证数据完整，宁丢一帧也不能
    输出被污染的姿态值。
    """
    parser = IncrementalWitFrameParser()
    frame = build_angle_frame(0, 0, 45)
    parser.feed(frame[:5])
    parser.feed(b"\x00")  # 杂质插入帧中间
    assert parser.feed(frame[5:]) == []
    # 该帧作废（校验失败），但解析器不应失步：下一帧正常解析
    good = build_angle_frame(0, 0, 60)
    samples = parser.feed(good)
    assert len(samples) == 1
    assert samples[0].yaw_deg == pytest.approx(60, abs=0.01)
    assert parser.stats().checksum_errors >= 1


def test_byte_by_byte_feed_never_loses_a_frame():
    parser = IncrementalWitFrameParser()
    frames = [build_angle_frame(0, 0, i) for i in range(5)]
    collected = []
    for frame in frames:
        for byte in frame:
            collected.extend(parser.feed(bytes([byte])))
    assert len(collected) == 5
    assert [round(s.yaw_deg) for s in collected] == [0, 1, 2, 3, 4]
    assert parser.stats().frames_ok == 5
    assert parser.stats().checksum_errors == 0


def test_bad_checksum_is_dropped_and_counted():
    parser = IncrementalWitFrameParser()
    frame = bytearray(build_angle_frame(0, 0, 60))
    frame[10] = (frame[10] + 1) % 256  # 破坏校验和
    samples = parser.feed(bytes(frame))
    assert samples == []
    stats = parser.stats()
    assert stats.checksum_errors == 1
    assert stats.frames_ok == 0


def test_parser_resynchronises_after_corrupt_frame():
    """坏帧之后的好帧仍应被解析出来（不能因一次错误永久失步）。"""
    parser = IncrementalWitFrameParser()
    good = build_angle_frame(0, 0, 77)
    corrupt = bytearray(good)
    corrupt[10] = (corrupt[10] + 1) % 256
    samples = parser.feed(bytes(corrupt) + good)
    assert len(samples) == 1
    assert samples[0].yaw_deg == pytest.approx(77, abs=0.01)
    assert parser.stats().checksum_errors == 1
    assert parser.stats().frames_ok == 1


def test_garbage_prefix_is_discarded_and_counted():
    parser = IncrementalWitFrameParser()
    garbage = b"\x01\x02\x03\x04\x05"
    samples = parser.feed(garbage + build_angle_frame(0, 0, 12))
    assert len(samples) == 1
    extended = parser.extended_stats()
    assert extended["resync_bytes"] >= len(garbage)


def test_random_noise_does_not_crash():
    import random

    parser = IncrementalWitFrameParser()
    rng = random.Random(20261120)
    for _ in range(50):
        parser.feed(bytes(rng.randrange(256) for _ in range(37)))
    # 噪声后仍能正确解析合法帧
    samples = parser.feed(build_angle_frame(0, 0, 5))
    assert len(samples) == 1


def test_gyro_frame_is_associated_with_following_angle_frame():
    parser = IncrementalWitFrameParser()
    samples = parser.feed(build_gyro_frame(1.0, 2.0, 3.0) + build_angle_frame(0, 0, 9))
    assert len(samples) == 1
    assert samples[0].gyro_dps == pytest.approx((1.0, 2.0, 3.0), abs=0.1)


def test_gyro_without_angle_is_not_fabricated_into_pose():
    parser = IncrementalWitFrameParser()
    assert parser.feed(build_gyro_frame(1.0, 2.0, 3.0)) == []
    assert parser.stats().frames_ok == 1


def test_reset_clears_buffer_and_stats():
    parser = IncrementalWitFrameParser()
    frame = build_angle_frame(0, 0, 1)
    parser.feed(frame[:5])
    assert parser.buffered_bytes == 5
    parser.reset()
    assert parser.buffered_bytes == 0
    assert parser.stats().frames_ok == 0
    assert parser.stats().bytes_consumed == 0


def test_frames_by_type_breakdown():
    parser = IncrementalWitFrameParser()
    parser.feed(build_angle_frame(0, 0, 1) + build_gyro_frame(0, 0, 0))
    stats = parser.extended_stats()
    assert stats["frames_by_type"][0x53] == 1
    assert stats["frames_by_type"][0x52] == 1


def test_buffer_overflow_is_bounded():
    """异常膨胀的输入不应让缓冲无限增长。"""
    parser = IncrementalWitFrameParser(max_buffer_bytes=64)
    parser.feed(b"\x55" * 500)
    assert parser.buffered_bytes <= 64


def test_empty_feed_is_noop():
    parser = IncrementalWitFrameParser()
    assert parser.feed(b"") == []
    assert parser.stats().frames_ok == 0


def test_every_parsed_frame_passed_checksum():
    """解析器统计的正常帧数必须与校验通过的帧数一致。"""
    parser = IncrementalWitFrameParser()
    frame = build_angle_frame(0, 0, 1)
    assert verify_checksum(frame)
    parser.feed(frame)
    assert parser.stats().frames_ok == 1
    assert parser.stats().checksum_errors == 0


class TestFrameRingBuffer:
    def test_keeps_last_n_items(self):
        buffer = FrameRingBuffer(capacity=3)
        for value in range(5):
            buffer.push(value)
        assert buffer.snapshot() == [2, 3, 4]
        assert len(buffer) == 3

    def test_rejects_invalid_capacity(self):
        with pytest.raises(ValueError):
            FrameRingBuffer(capacity=0)
