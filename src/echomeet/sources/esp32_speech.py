"""Receive ESP32 directions and transcribe speech locally for the live HUD."""

from __future__ import annotations

import base64
import binascii
import math
import re
import time
from collections import deque
from queue import Empty, Full, Queue, SimpleQueue
from threading import Event, Thread

import numpy as np
import serial
from serial.tools.list_ports import comports

from echomeet.core.events import DoaPayload


SAMPLE_RATE = 16_000
FRAME_SAMPLES = 256
_DOA = re.compile(rb"^\s*\d+ ms \| az\s+([+-]\d+) el\s+[+-]\d+ \| conf\s+(\d+)%.*?\| (OK|--) \d+/\d+")
_DOA_MIRROR = re.compile(rb"\| " + "镜像".encode("utf-8") + rb"\s+([+-]\d{1,3})\s*$")


def detect_esp32_port() -> str:
    try:
        ports = [port.device for port in comports() if (port.vid, port.pid) == (0x303A, 0x1001)]
    except OSError:
        return ""
    return ports[0] if len(ports) == 1 else ""


def parse_direction(line: bytes) -> DoaPayload | None:
    match = _DOA.match(line)
    if not match or int(match[2]) > 100:
        return None
    # The firmware uses positive-right angles. EchoMeet's radar uses positive-left.
    angle = -int(match[1])
    valid = match[3] == b"OK"
    mirror = _DOA_MIRROR.search(line, match.end()) if valid else None
    return DoaPayload(angle, valid, "esp32-gcc-phat", int(match[2]) / 100,
                      azimuth_array_deg=angle, mirror_azimuth_array_deg=-int(mirror[1]) if mirror else None)


def parse_audio(line: bytes) -> tuple[int, np.ndarray] | None:
    fields = line.split()
    if len(fields) != 3 or fields[0] not in (b"AUDIO1", b"AUDIO2") or not fields[1].isdigit():
        return None
    channel_count = 2 if fields[0] == b"AUDIO2" else 1
    try:
        pcm = base64.b64decode(fields[2], validate=True)
    except binascii.Error:
        return None
    if len(pcm) != FRAME_SAMPLES * channel_count * 2 or len(fields[1]) > 10:
        return None
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    if channel_count == 2:
        samples = samples.reshape(FRAME_SAMPLES, 2)
    return int(fields[1]), samples


class SpeechSegments:
    """Keep a short pre-roll, then submit a phrase after a pause or eight seconds."""

    def __init__(self, rate: int, block_size: int) -> None:
        self.rate = rate
        self.pre_roll: deque[np.ndarray] = deque(maxlen=max(2, round(0.25 * rate / block_size)))
        self.noise_rms: float | None = None
        self.reset()

    def reset(self) -> None:
        self.pre_roll.clear()
        self.blocks: list[np.ndarray] = []
        self.size = self.voiced = self.silence = 0

    def push(self, block: np.ndarray) -> np.ndarray | None:
        # MEMS microphone PCM may have a DC offset. Remove it before gating/ASR.
        block = block - block.mean()
        energy = float(np.sqrt(np.mean(block * block)))
        if self.noise_rms is None:
            self.noise_rms = energy
        elif energy < self.noise_rms or not self.blocks:
            # Track quiet background faster than increases from the opening of a phrase.
            adaptation = 0.06 if energy < self.noise_rms else 0.008
            self.noise_rms += adaptation * (energy - self.noise_rms)
        voiced = energy >= max(0.0012, 1.25 * self.noise_rms)
        if not self.blocks and not voiced:
            self.pre_roll.append(block)
            return None
        if not self.blocks:
            self.blocks.extend(self.pre_roll)
            self.size = sum(len(part) for part in self.pre_roll)
            self.pre_roll.clear()
        self.blocks.append(block)
        self.size += len(block)
        self.voiced += len(block) if voiced else 0
        self.silence = 0 if voiced else self.silence + len(block)
        if self.silence < 0.65 * self.rate and self.size < 8 * self.rate:
            return None
        samples = np.concatenate(self.blocks) if self.voiced >= 0.18 * self.rate else None
        self.reset()
        return samples


class Esp32Speech:
    def __init__(self, port: str, *, computer_mic: bool = False) -> None:
        self.port = port
        self.computer_mic = computer_mic
        self.updates: SimpleQueue[tuple[str, object]] = SimpleQueue()
        self._waveforms: deque[np.ndarray] = deque(maxlen=1)
        self._phrases: Queue[tuple[np.ndarray, int]] = Queue(maxsize=2)
        self._stop = Event()
        self._model_ready = Event()

    def start(self) -> None:
        targets = [self._read_board, self._transcribe]
        if self.computer_mic:
            targets.append(self._read_computer_mic)
        for target in targets:
            Thread(target=target, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def take_waveform(self) -> np.ndarray | None:
        """Take the latest two contiguous stereo blocks without queuing old views."""
        try:
            return self._waveforms.pop()
        except IndexError:
            return None

    def _submit(self, samples: np.ndarray | None, rate: int) -> None:
        if samples is None or not self._model_ready.is_set():
            return
        try:
            self._phrases.put_nowait((samples, rate))
        except Full:
            self.updates.put(("status", "识别速度跟不上，请稍停再说"))

    def _read_board(self) -> None:
        board = serial.Serial(baudrate=115200, timeout=0.12, write_timeout=0.25)
        board.port = self.port
        board.dtr = board.rts = False
        segmenter = SpeechSegments(SAMPLE_RATE, FRAME_SAMPLES)
        pending = bytearray()
        last_sequence = None
        previous_stereo = None
        audio_channels = 0
        next_request = 0.0
        last_audio = time.monotonic()
        waiting_reported = False
        try:
            with board:
                self.updates.put(("board", f"{self.port} 已打开，等待方位数据"))
                got_direction = False
                while not self._stop.is_set():
                    now = time.monotonic()
                    if now >= next_request:
                        next_request = now + 1.0
                        try:
                            board.write(b"+~")
                        except serial.SerialTimeoutException:
                            # A previous firmware can keep emitting directions without reading RX.
                            pass
                        if now - last_audio > 3 and not waiting_reported:
                            self._waveforms.clear()
                            previous_stereo = None
                            segmenter.reset()
                            self.updates.put(("waveform", ("等待 ESP32 音频，请检查板端固件", False)))
                            waiting_reported = True
                    pending.extend(board.read(min(4096, board.in_waiting or 1)))
                    lines = pending.split(b"\n")
                    pending = lines.pop()
                    if len(pending) > 4096:
                        pending.clear()
                    for line in lines:
                        direction = parse_direction(line)
                        if direction is not None:
                            if not got_direction:
                                self.updates.put(("board", f"{self.port} 正在接收双麦方位"))
                                got_direction = True
                            self.updates.put(("direction", direction))
                        audio = parse_audio(line)
                        if audio is None:
                            continue
                        sequence, block = audio
                        if audio_channels != block.ndim or waiting_reported:
                            message = "ESP32 两路同步波形 16 kHz" if block.ndim == 2 else "ESP32 只输出混音，独立波形需要更新固件"
                            self.updates.put(("waveform", (message, block.ndim == 2)))
                            if not self.computer_mic:
                                self.updates.put(("status", "ESP32 双麦已开始送音频，请说话"))
                            waiting_reported = False
                        if audio_channels != block.ndim or (last_sequence is not None and sequence != (last_sequence + 1) % (1 << 32)):
                            segmenter.reset()
                            previous_stereo = None
                        audio_channels = block.ndim
                        last_sequence = sequence
                        last_audio = now
                        if block.ndim == 2:
                            if previous_stereo is not None:
                                self._waveforms.append(np.concatenate((previous_stereo, block)))
                            previous_stereo = block
                        if not self.computer_mic:
                            mono = block.mean(axis=1) if block.ndim == 2 else block
                            self._submit(segmenter.push(mono), SAMPLE_RATE)
                try:
                    board.write(b"!")
                except serial.SerialTimeoutException:
                    pass  # The board also stops automatically when the request expires.
        except (OSError, serial.SerialException) as exc:
            self.updates.put(("board", f"{self.port} 连接失败或已断开：{exc}"))

    def _read_computer_mic(self) -> None:
        import sounddevice as sd

        try:
            rate = int(sd.query_devices(kind="input")["default_samplerate"])
            block_size = rate // 50
            segmenter = SpeechSegments(rate, block_size)
            with sd.InputStream(samplerate=rate, blocksize=block_size, channels=1) as mic:
                self.updates.put(("status", "电脑默认麦克风已开启，请说话"))
                while not self._stop.is_set():
                    block, overflowed = mic.read(block_size)
                    if overflowed:
                        segmenter.reset()
                    self._submit(segmenter.push(block[:, 0]), rate)
        except (sd.PortAudioError, ValueError) as exc:
            self.updates.put(("status", f"电脑麦克风不可用：{exc}"))

    def _transcribe(self) -> None:
        try:
            from faster_whisper import WhisperModel
            from huggingface_hub.errors import LocalEntryNotFoundError
            from scipy.signal import resample_poly
        except ImportError:
            self.updates.put(("model", "语音识别依赖未安装，请安装项目的 speech 扩展"))
            return
        try:
            self.updates.put(("model", "正在加载本地中文识别模型"))
            try:
                model = WhisperModel("base", device="cpu", compute_type="int8", local_files_only=True)
            except LocalEntryNotFoundError:
                self.updates.put(("model", "首次运行，正在下载中文识别模型"))
                model = WhisperModel("base", device="cpu", compute_type="int8")
            self._model_ready.set()
            self.updates.put(("model", "中文识别已就绪"))
            while not self._stop.is_set():
                try:
                    samples, rate = self._phrases.get(timeout=0.2)
                except Empty:
                    continue
                if rate != SAMPLE_RATE:
                    divisor = math.gcd(rate, SAMPLE_RATE)
                    samples = resample_poly(samples, SAMPLE_RATE // divisor, rate // divisor)
                gain = min(48.0, 0.8 / max(0.001, float(np.max(np.abs(samples)))))
                segments, _ = model.transcribe(samples * gain, language="zh", beam_size=1,
                                               vad_filter=True, condition_on_previous_text=False,
                                               initial_prompt="以下是简体中文普通话字幕。")
                caption = "".join(segment.text for segment in segments).strip()
                if caption and not self._stop.is_set():
                    self.updates.put(("caption", caption))
        except Exception as exc:
            self.updates.put(("model", f"中文识别不可用：{exc}"))
        finally:
            self._model_ready.clear()
