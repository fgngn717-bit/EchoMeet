"""多通道音频实时采集数据源（P2/G1）。

- 采集在**工作线程**中进行（docs/04 §8），UI 只渲染；
- 样本本体存入 :class:`~echomeet.sources.buffers.BufferRegistry`，
  事件里只带 ``buffer_id``（AudioPayload）；
- 通道数不足、格式不符、打开失败一律显式报错，**绝不**用复制通道冒充四麦；
- ``raw_channels_verified`` 只有在实测确认四路独立原始信号后才可置 True，
  本模块**恒为 False**（G1 未通过前不允许置 True）。

诚实性：本源即便成功采到 6 路数据，也只代表"采到了 6 路"，
不代表通道身份与几何已确认（那需要固定方位声源试验）。
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass

import numpy as np

from echomeet.core.errors import DeviceError
from echomeet.core.events import (
    AudioPayload,
    DeviceStatusPayload,
    EventEnvelope,
    EventType,
)
from echomeet.core.session import Session
from echomeet.core.settings import AudioSettings
from echomeet.core.status import DeviceState, SourceMode
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc
from echomeet.devices.audio import probe as audio_probe
from echomeet.sources.base import DataSource
from echomeet.sources.bus import EventBus
from echomeet.sources.buffers import BoundedBufferRegistry, BufferRegistry

#: 音频帧事件有效期（200ms）
AUDIO_TTL_NS = 200_000_000


@dataclass
class AudioSourceStats:
    """音频源统计（丢帧与背压可观测）。"""

    published: int = 0
    dropped: int = 0
    publish_errors: int = 0
    frames_read: int = 0

    def describe(self) -> str:
        return (
            f"已读 {self.frames_read} 帧，发布 {self.published} 条音频事件，"
            f"丢弃 {self.dropped} 帧（队列满），发布失败 {self.publish_errors} 次"
        )


class AudioLiveSource(DataSource):
    """XVF3800 多通道音频实时数据源。"""

    mode = SourceMode.LIVE

    def __init__(
        self,
        settings: AudioSettings,
        source_id: str = "live:xvf3800",
        queue_maxsize: int = 128,
        blocksize: int = 1024,
        channel_map_id: str | None = None,
        buffers: BufferRegistry | None = None,
    ) -> None:
        super().__init__(source_id)
        self._settings = settings
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=queue_maxsize)
        self._stop_event = threading.Event()
        self._reader: threading.Thread | None = None
        self._stats = AudioSourceStats()
        self._blocksize = blocksize
        self._channel_map_id = channel_map_id
        self._buffers = buffers if buffers is not None else BoundedBufferRegistry()
        self._device_index = None
        self._ready_event = threading.Event()
        self._stream = None
        self._device_name = ""
        self._error = ""
        self._last_error = ""
        self._sample_rate = settings.sample_rate_hz
        self._sample_callback = None

    # ---- 可视化钩子 ----

    def set_sample_callback(self, callback) -> None:
        """注册样本回调 ``callback(samples: np.ndarray)``。

        在**采集线程**调用，参数形状 ``(n, channels)``。订阅方必须自行保证
        线程安全 —— UI 侧应通过 Qt Signal 把数据投递回主线程再渲染。

        这个钩子是"硬件接入 → 波形/频谱显示"的**唯一通路**：
        设备层只负责把样本交出来，不关心谁在画图。
        """
        self._sample_callback = callback

    # ---- 属性 ----

    @property
    def stats(self) -> AudioSourceStats:
        return self._stats

    @property
    def buffers(self) -> BoundedBufferRegistry:
        return self._buffers

    @property
    def device_name(self) -> str:
        return self._device_name

    @property
    def last_error(self) -> str:
        return self._error or self._last_error

    @property
    def channel_count(self) -> int:
        return self._settings.channels

    # ---- 生命周期 ----

    def open(self) -> None:
        """校验设备与通道数（不打开流；流在 start 的工作线程里打开）。"""
        inputs = audio_probe.enumerate_audio_inputs()
        if not inputs:
            raise DeviceError(
                "未枚举到任何音频输入端点，无法启动实时采集（P2/G1）。"
                "请接入 XVF3800 并确认 Windows 音频驱动正常。"
            )
        pattern = self._settings.preferred_name_pattern.lower()
        matched = [i for i in inputs if pattern in i.name.lower()]
        target = matched[0] if matched else inputs[0]
        if target.max_input_channels < self._settings.channels:
            raise DeviceError(
                f"设备 '{target.name}' 最多支持 {target.max_input_channels} 路输入，"
                f"低于要求的 {self._settings.channels} 路。"
                "若设备当前只提供处理后的 1/2 路，请按 P2 阻塞流程核对固件与通道布局；"
                "**禁止**用复制通道冒充四路原始麦。"
            )
        self._device_name = target.name
        self._device_index = target.index
        # 使用用户配置的采样率，禁止静默改成设备默认采样率。
        self._sample_rate = self._settings.sample_rate_hz

    def start(self, bus: EventBus) -> None:
        """开始采集。必须先 bind(session)。"""
        if self._session is None:
            raise DeviceError("AudioLiveSource.start 前必须 bind(session)")
        try:
            self.open()
        except DeviceError as exc:
            self._publish_status(bus, DeviceState.ERROR, str(exc))
            raise

        self._stop_event.clear()
        self._ready_event.clear()
        self._error = ""
        self._last_error = ""
        self._reader = threading.Thread(
            target=self._read_loop, name="echomeet-audio-reader", daemon=True
        )
        self._reader.start()
        if not self._ready_event.wait(3.0) or self._error:
            reason=self._error or "音频设备打开超时"
            self.stop()
            raise DeviceError(reason)
        self._publish_status(bus,DeviceState.STREAMING,
            f"开始采集 {self._settings.channels} 路音频；原始通道未实测核对")

    def stop(self) -> None:
        self._stop_event.set()
        if self._stream is not None:
            try:
                self._stream.abort()
            except Exception:
                pass
        if self._reader is not None:
            self._reader.join(timeout=2.0)
            self._reader = None
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    # ---- 内部 ----

    def _read_loop(self) -> None:
        """工作线程：打开音频流并循环读取多通道块。"""
        try:
            import sounddevice as sd
        except Exception as exc:
            self._error = f"音频后端不可用：{exc}"
            self._stop_event.set()
            return

        try:
            with sd.RawInputStream(
                samplerate=self._sample_rate,
                blocksize=self._blocksize,
                device=self._device_index,
                channels=self._settings.channels,
                dtype="int16",
            ) as stream:
                self._stream=stream
                self._ready_event.set()
                while not self._stop_event.is_set():
                    block, _overflowed = stream.read(self._blocksize)
                    if block is None or len(block) == 0:
                        continue
                    data = np.frombuffer(block, dtype=np.int16).copy()
                    if data.ndim == 1:
                        data = data.reshape(-1, self._settings.channels)
                    self._stats.frames_read += data.shape[0]
                    # 可视化钩子：**在 worker 线程**回调，订阅方必须自行
                    # 保证线程安全（UI 侧用 Qt Signal 投递回主线程）。
                    if self._sample_callback is not None:
                        try:
                            self._sample_callback(data)
                        except Exception:  # noqa: BLE001 - 可视化不得影响采集
                            pass
                    try:
                        self._queue.put_nowait((data,now_monotonic_ns()))
                    except queue.Full:
                        try:
                            self._queue.get_nowait()
                            self._stats.dropped += 1
                            self._queue.put_nowait((data,now_monotonic_ns()))
                        except queue.Empty:  # pragma: no cover
                            self._stats.dropped += 1
        except Exception as exc:
            if not self._stop_event.is_set():
                self._error = f"音频采集失败：{exc}"
            self._stop_event.set()
        finally:
            self._stream=None
            self._ready_event.set()

    def publish_pending(self, bus: EventBus) -> int:
        """把队列中的音频块发布为 ``AUDIO_FRAME`` 事件，返回发布数量。"""
        if self._session is None:
            raise DeviceError("AudioLiveSource 未绑定会话，不能发布")
        count = 0
        while True:
            try:
                data = self._queue.get_nowait()
            except queue.Empty:
                break
            captured=None
            if isinstance(data,tuple):data,captured=data
            envelope = self._build_envelope(data, self._session,captured)
            try:
                bus.publish(envelope)
                self._stats.published += 1
                count += 1
            except Exception:  # noqa: BLE001 - 单条失败不阻断后续
                self._stats.publish_errors += 1
        if self._error and self._stop_event.is_set():
            self._publish_status(bus, DeviceState.DISCONNECTED, self._error)
            self._last_error=self._error
            self._error = ""
        return count

    def _build_envelope(self, data: np.ndarray, session: Session, captured_ns: int | None = None) -> EventEnvelope:
        buffer_id = self._buffers.put(data)
        captured = now_monotonic_ns() if captured_ns is None else captured_ns
        sequence = self.next_sequence()
        return EventEnvelope(
            event_id=f"{self._source_id}-{sequence}",
            session_id=session.session_id,
            sequence=sequence,
            event_type=EventType.AUDIO_FRAME,
            source_mode=self.mode,
            source_id=self._source_id,
            monotonic_ns=captured,
            time_domain=TimeDomain.HOST_MONOTONIC,
            utc=now_utc(),
            expires_monotonic_ns=captured + AUDIO_TTL_NS,
            payload=AudioPayload(
                buffer_id=buffer_id,
                channel_count=int(data.shape[1]),
                sample_rate_hz=int(self._sample_rate),
                sample_count=int(data.shape[0]),
                channel_map_id=self._channel_map_id,
            ),
        )

    def _publish_status(self, bus: EventBus, state: DeviceState, detail: str) -> None:
        if self._session is None:
            return
        try:
            sequence = self.next_sequence()
            bus.publish(
                EventEnvelope(
                    event_id=f"{self._source_id}-status-{sequence}",
                    session_id=session.session_id,
                    sequence=sequence,
                    event_type=EventType.DEVICE_STATUS,
                    source_mode=self.mode,
                    source_id=self._source_id,
                    monotonic_ns=now_monotonic_ns(),
                    utc=now_utc(),
                    payload=DeviceStatusPayload(
                        kind="audio", state=state.value, detail=detail
                    ),
                )
            )
        except Exception:  # noqa: BLE001
            pass
