"""多通道音频录制（P2/G1 实现）。

设计要点：
- **只使用后端真实提供的多通道数据**。绝不把单声道复制成多路冒充四麦：
  打开设备后先核对 ``max_input_channels``，若少于要求通道数立即报错。
- 录音以 WAV（PCM int16）落盘，保留原始样本，便于离线复核通道统计。
- 录制统计（每路 RMS/峰值/静音率/相关性）在录制后立即计算，是 G1 的证据；
  但"通道身份"（哪一路是原始麦、阵列前向在哪）必须由官方固件文档 +
  固定方位声源实测确认，本模块**不猜测**。
- 静音/无声时统计仍会生成（各路 RMS≈0），报告会显式提示这是静音数据，
  不能作为通道可用的证据。
"""

from __future__ import annotations

import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from echomeet.core.errors import DeviceError
from echomeet.core.settings import AudioSettings
from echomeet.devices.audio.channel_stats import (
    MultichannelStats,
    compute_multichannel_stats,
    format_stats_report,
)
from echomeet.devices.audio.capture import ChannelStats, MultichannelRecorder
from echomeet.devices.audio.probe import AudioEndpointInfo, enumerate_audio_inputs


@dataclass(frozen=True)
class RecordingResult:
    """一次录制的产物（WAV 路径 + 统计）。"""

    wav_path: Path
    stats: MultichannelStats
    device_name: str
    sample_rate_hz: int
    channel_count: int
    duration_s: float

    def to_channel_stats(self) -> list[ChannelStats]:
        """转成接口层的 ChannelStats 列表（保留相关性信息）。"""
        return [
            ChannelStats(
                channel_index=stat.channel_index,
                rms=stat.rms,
                peak=stat.peak,
                silent_ratio=stat.silent_ratio,
                correlated_with={
                    f"{p.channel_a}-{p.channel_b}": p.correlation
                    for p in self.stats.pairs
                    if stat.channel_index in (p.channel_a, p.channel_b)
                },
            )
            for stat in self.stats.channels
        ]

    def report_markdown(self) -> str:
        """生成中文 Markdown 片段（写入硬件能力报告）。"""
        lines = [
            f"- 设备：{self.device_name}",
            f"- 采样率：{self.sample_rate_hz} Hz，通道数：{self.channel_count}",
            f"- 时长：{self.duration_s:.2f} s",
            f"- 录音文件：{self.wav_path}",
            "",
            format_stats_report(self.stats),
        ]
        return "\n".join(lines)


class SoundDeviceMultichannelRecorder(MultichannelRecorder):
    """基于 sounddevice/PortAudio 的真实多通道录制器。

    使用 ``RawInputStream`` + ``dtype=int16`` 抓取原始 PCM；
    设备独占/重试失败时显式报错，不静默降级为单声道。
    """

    def __init__(
        self,
        settings: AudioSettings,
        output_dir: Path | str | None = None,
    ) -> None:
        self._settings = settings
        self._output_dir = Path(output_dir) if output_dir else None

    def _resolve_device_index(self, device_hint: str | None) -> tuple[int, str]:
        """定位输入设备索引与名称。

        优先精确/模糊匹配 device_hint，其次匹配配置的 preferred_name_pattern；
        都不中则用系统默认输入设备（index 0 意义上的第一个输入端点）。
        """
        inputs = enumerate_audio_inputs()
        if not inputs:
            raise DeviceError(
                "系统未枚举到任何音频输入端点，无法录制（P2/G1）。"
                "请接入 XVF3800 并确认 Windows 已安装对应 USB 音频驱动。"
            )

        if device_hint:
            hint = device_hint.strip().lower()
            for info in inputs:
                if info.name.lower() == hint or info.device_id.lower() == hint:
                    return info.index, info.name
            for info in inputs:
                if hint in info.name.lower():
                    return info.index, info.name
            raise DeviceError(
                f"未找到名为 '{device_hint}' 的输入设备；"
                f"当前输入端点：{'、'.join(i.name for i in inputs)}"
            )

        pattern = self._settings.preferred_name_pattern.lower()
        for info in inputs:
            if pattern in info.name.lower():
                return info.index, info.name

        return inputs[0].index, inputs[0].name

    def record(
        self,
        seconds: float,
        device_hint: str | None = None,
    ) -> tuple[str, list[ChannelStats]]:
        """录制一段多通道音频，返回 (WAV 路径, 每通道统计列表)。"""
        result = self.record_detailed(seconds, device_hint)
        return str(result.wav_path), result.to_channel_stats()

    def record_detailed(
        self,
        seconds: float,
        device_hint: str | None = None,
        output_path: Path | str | None = None,
    ) -> RecordingResult:
        """录制并返回完整产物（含多通道统计与设备信息）。"""
        if seconds <= 0:
            raise DeviceError(f"录制时长必须为正数：{seconds}")

        try:
            import sounddevice as sd
        except Exception as exc:
            raise DeviceError(
                f"音频后端不可用（sounddevice 加载失败：{exc}）；无法录制（P2/G1）"
            ) from exc

        device_index, device_name = self._resolve_device_index(device_hint)

        try:
            info = sd.query_devices(device_index, "input")
        except Exception as exc:
            raise DeviceError(f"查询输入设备 {device_index} 失败：{exc}") from exc

        max_input_channels = int(info.get("max_input_channels", 0))
        required = self._settings.channels
        if max_input_channels < required:
            raise DeviceError(
                f"设备 '{device_name}' 最多支持 {max_input_channels} 路输入，"
                f"低于要求的 {required} 路；"
                "若只能取到处理后的 1/2 路，请按 P2 诊断流程核对固件与通道布局，"
                "**不要**用复制通道冒充四路原始麦。"
            )

        sample_rate = int(self._settings.sample_rate_hz)
        device_rate = float(info.get("default_samplerate", sample_rate) or sample_rate)
        if abs(device_rate - sample_rate) > 1:
            # 端口设备通常会自行转换；这里只是记录实际使用的采样率。
            sample_rate = int(round(device_rate))

        frames: list[np.ndarray] = []
        collected = 0
        target_frames = int(seconds * sample_rate)

        try:
            with sd.RawInputStream(
                samplerate=sample_rate,
                blocksize=1024,
                device=device_index,
                channels=required,
                dtype="int16",
            ) as stream:
                while collected < target_frames:
                    block, _overflowed = stream.read(1024)
                    if block is None or len(block) == 0:
                        break
                    block_array = np.asarray(block, dtype=np.int16)
                    if block_array.ndim == 1:
                        block_array = block_array.reshape(-1, required)
                    frames.append(block_array)
                    collected += block_array.shape[0]
        except Exception as exc:
            raise DeviceError(
                f"录制失败（设备 '{device_name}'，{required} 路 @ {sample_rate} Hz）：{exc}；"
                "若设备被其他程序占用或独占，请先关闭占用方后重试。"
            ) from exc

        if not frames:
            raise DeviceError(
                f"未采集到任何音频数据（设备 '{device_name}'）；"
                "请确认设备已连接且固件正常输出。"
            )

        data = np.concatenate(frames, axis=0)
        if data.shape[1] != required:  # pragma: no cover - 防御性
            raise DeviceError(f"采集到 {data.shape[1]} 路，与要求的 {required} 路不符")

        path = Path(output_path) if output_path else self._default_output_path(device_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_wav(path, data, sample_rate)

        stats = compute_multichannel_stats(data, sample_rate)
        return RecordingResult(
            wav_path=path,
            stats=stats,
            device_name=device_name,
            sample_rate_hz=sample_rate,
            channel_count=required,
            duration_s=data.shape[0] / float(sample_rate),
        )

    def _default_output_path(self, device_name: str) -> Path:
        base = self._output_dir or (Path.cwd() / "recordings")
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in device_name)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return base / f"multichannel-{safe}-{stamp}.wav"


def _write_wav(path: Path, data: np.ndarray, sample_rate: int) -> None:
    """把 (帧, 通道) 的 int16 数据写成 PCM WAV。"""
    interleaved = data.reshape(-1)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(int(data.shape[1]))
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(interleaved.astype(np.int16).tobytes())
