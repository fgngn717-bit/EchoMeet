"""WIT 协议增量解析器（P3/G2）。

职责：把任意切分的串口字节流转成"一帧一帧"的解析结果，且**永不因脏数据崩溃**。

健壮性要求（路线图 P3）：
- 多包粘连：一次 feed 含多帧时全部解析；
- 半包：字节不足 11 字节时保留到下次 feed；
- 坏校验：丢弃该帧并计数，随后继续寻找下一个 0x55 前导；
- 断线/乱码：任意字节流都不抛异常，只累计统计。

统计口径（ParserStats）是 G2 的验收证据之一：解析器必须能证明
"坏包被隔离、正常包不丢失"。
"""

from __future__ import annotations

from collections import deque

from echomeet.devices.imu.protocol import (
    FRAME_LENGTH,
    HEADER,
    decode_frame,
    verify_checksum,
)
from echomeet.devices.imu.stream import ImuSample, ParserStats, WitFrameParser


class IncrementalWitFrameParser(WitFrameParser):
    """基于缓冲区的增量 WIT 帧解析器。

    典型用法::

        parser = IncrementalWitFrameParser()
        for chunk in serial.read(64):
            for sample in parser.feed(chunk):
                print(sample.yaw_deg)
    """

    def __init__(self, max_buffer_bytes: int = 4096) -> None:
        if max_buffer_bytes < FRAME_LENGTH:
            raise ValueError(f"缓冲区上限过小：{max_buffer_bytes}")
        self._buffer = bytearray()
        self._max_buffer_bytes = max_buffer_bytes
        self._frames_ok = 0
        self._checksum_errors = 0
        self._partial_frames = 0
        self._bytes_consumed = 0
        self._resync_bytes = 0
        self._frames_by_type: dict[int, int] = {}

    # ---- WitFrameParser 合同 ----

    def feed(self, data: bytes) -> list[ImuSample]:
        """喂入任意长度字节，返回本次解析出的姿态采样。

        只返回**角度帧**（0x53）的采样；角速度帧会被关联到最近一次角度采样上
        （若已解析），否则丢弃其角速度数据而不臆造姿态。
        """
        if not data:
            return []
        self._buffer.extend(data)
        samples: list[ImuSample] = []
        pending_gyro: tuple[float, float, float] | None = None

        while True:
            # 1) 丢弃前导噪声，直到找到 0x55
            index = self._buffer.find(bytes([HEADER]))
            if index < 0:
                self._resync_bytes += len(self._buffer)
                self._bytes_consumed += len(self._buffer)
                self._buffer.clear()
                break
            if index > 0:
                self._resync_bytes += index
                self._bytes_consumed += index
                del self._buffer[:index]

            # 2) 半包：不足以拼满一帧，先留着
            if len(self._buffer) < FRAME_LENGTH:
                break

            frame = bytes(self._buffer[:FRAME_LENGTH])

            # 3) 校验失败：丢弃这一帧的前导字节后继续重同步
            if not verify_checksum(frame):
                self._checksum_errors += 1
                self._bytes_consumed += 1
                del self._buffer[:1]
                continue

            # 4) 校验通过：解析并消费
            del self._buffer[:FRAME_LENGTH]
            self._bytes_consumed += FRAME_LENGTH
            self._frames_ok += 1
            self._frames_by_type[frame[1]] = self._frames_by_type.get(frame[1], 0) + 1

            decoded = decode_frame(frame)
            if decoded.is_gyro and decoded.payload is not None:
                gyro = decoded.payload
                pending_gyro = (gyro.wx_dps, gyro.wy_dps, gyro.wz_dps)
            elif decoded.is_angle and decoded.payload is not None:
                angle = decoded.payload
                samples.append(
                    ImuSample(
                        roll_deg=angle.roll_deg,
                        pitch_deg=angle.pitch_deg,
                        yaw_deg=angle.yaw_wrapped_deg,
                        gyro_dps=pending_gyro,
                        frame_type=decoded.frame_type,
                    )
                )
                pending_gyro = None

        # 5) 缓冲异常膨胀保护：丢弃最旧数据并计数（不允许无限增长）
        if len(self._buffer) > self._max_buffer_bytes:
            overflow = len(self._buffer) - self._max_buffer_bytes
            del self._buffer[:overflow]
            self._resync_bytes += overflow
            self._bytes_consumed += overflow

        return samples

    def stats(self) -> ParserStats:
        """累计解析统计。"""
        return ParserStats(
            frames_ok=self._frames_ok,
            checksum_errors=self._checksum_errors,
            partial_frames=self._partial_frames,
            bytes_consumed=self._bytes_consumed,
        )

    def extended_stats(self) -> dict[str, object]:
        """扩展统计：含重同步字节数与按类型分帧计数（G2 证据用）。"""
        return {
            "frames_ok": self._frames_ok,
            "checksum_errors": self._checksum_errors,
            "resync_bytes": self._resync_bytes,
            "bytes_consumed": self._bytes_consumed,
            "buffered_bytes": len(self._buffer),
            "frames_by_type": dict(sorted(self._frames_by_type.items())),
        }

    def reset(self) -> None:
        """清空缓冲与统计（重连或切换设备时调用）。"""
        self._buffer.clear()
        self._frames_ok = 0
        self._checksum_errors = 0
        self._partial_frames = 0
        self._bytes_consumed = 0
        self._resync_bytes = 0
        self._frames_by_type = {}

    @property
    def buffered_bytes(self) -> int:
        """当前缓存中的字节数（半包等待中）。"""
        return len(self._buffer)


class FrameRingBuffer:
    """最近 N 帧的环形缓冲（用于把角速度帧与角度帧配对，或做延迟分析）。"""

    def __init__(self, capacity: int = 64) -> None:
        if capacity < 1:
            raise ValueError("capacity 必须为正整数")
        self._capacity = capacity
        self._items: deque = deque(maxlen=capacity)

    def push(self, item) -> None:
        self._items.append(item)

    def snapshot(self) -> list:
        return list(self._items)

    def __len__(self) -> int:
        return len(self._items)
