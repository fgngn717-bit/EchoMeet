"""音频端点能力探测 CLI（P2/G1）。

用法：
    python -m echomeet.tools.probe_audio                 # 人类可读报告
    python -m echomeet.tools.probe_audio --json          # 机器可读 JSON
    python -m echomeet.tools.probe_audio --output reports/audio_capability_<date>.md
    python -m echomeet.tools.probe_audio --test-open     # 尝试打开目标设备（只读探测）

**不产生"通过"结论**：本工具只枚举端点能力，四路原始麦通道是否可用
必须由 ``record_multichannel`` 实测 + 固定方位声源确认后才能声称。

退出码：0 = 探测完成（不代表硬件通过）；2 = 后端完全不可用。
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from datetime import date
from pathlib import Path

from echomeet import __version__
from echomeet.core.settings import Settings
from echomeet.devices.audio.probe import (
    EXPECTED_CHANNEL_ROLES,
    AudioEndpointInfo,
    enumerate_audio_inputs,
)

#: 常见候选采样率（用于逐个尝试查询是否支持）
_CANDIDATE_RATES = (8000, 16000, 22050, 32000, 44100, 48000, 96000)


def _query_supported_rates(index: int, channels: int) -> list[int]:
    """尝试询问设备在给定通道数下支持的采样率（不可用时返回空）。"""
    try:
        import sounddevice as sd
    except Exception:
        return []

    supported: list[int] = []
    for rate in _CANDIDATE_RATES:
        try:
            sd.check_input_settings(
                device=index, channels=channels, samplerate=rate, dtype="int16"
            )
            supported.append(rate)
        except Exception:
            continue
    return supported


def _try_open(index: int, channels: int, rate: int) -> tuple[bool, str]:
    """只读试探：用 RawInputStream 打开极短时间，验证能否真实取到多通道。

    只读 0.1 秒即关闭，不落盘，不改变设备配置。
    """
    try:
        import sounddevice as sd
    except Exception as exc:
        return False, f"sounddevice 不可用：{exc}"
    try:
        with sd.RawInputStream(
            samplerate=rate, blocksize=512, device=index, channels=channels, dtype="int16"
        ) as stream:
            block, _ = stream.read(256)
            got = len(block) // (2 * channels) if block else 0
        if got <= 0:
            return False, "已打开但未读到样本"
        return True, f"成功打开并读到 {got} 帧（{channels} 路 @ {rate} Hz）"
    except Exception as exc:
        return False, f"打开失败：{exc}"


def build_report(settings: Settings, test_open: bool = False) -> dict[str, object]:
    """构造能力探测的结构化结果。"""
    inputs = enumerate_audio_inputs()
    pattern = settings.audio.preferred_name_pattern.lower()
    matched = [i for i in inputs if pattern in i.name.lower()]
    target = matched[0] if matched else None

    endpoints: list[dict[str, object]] = []
    for info in inputs:
        endpoints.append(_endpoint_dict(info, target, settings, test_open))

    return {
        "schema": "echomeet.audio_capability/1",
        "generated_utc": date.today().isoformat(),
        "software_version": __version__,
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "python": platform.python_version(),
        },
        "preferred_name_pattern": settings.audio.preferred_name_pattern,
        "requested": {
            "sample_rate_hz": settings.audio.sample_rate_hz,
            "channels": settings.audio.channels,
        },
        "target_found": target is not None,
        "target": _endpoint_dict(target, target, settings, test_open) if target else None,
        "endpoints": endpoints,
        "expected_channel_roles": EXPECTED_CHANNEL_ROLES,
        "verification_status": (
            "PENDING_HARDWARE"
            if target is None
            else "DETECTED_ONLY（枚举到设备，原始麦通道仍未经实测确认）"
        ),
        "honesty_note": (
            "本报告仅反映 Windows 端点枚举与短时打开测试，不构成四路原始麦通道的"
            "能力验证。G1 通过条件为：真实采到四路独立原始信号 + 固定方位声源确认"
            "通道顺序与阵列前向。"
        ),
    }


def _endpoint_dict(
    info: AudioEndpointInfo | None,
    target: AudioEndpointInfo | None,
    settings: Settings,
    test_open: bool,
) -> dict[str, object] | None:
    if info is None:
        return None
    is_target = target is not None and info.index == target.index
    data: dict[str, object] = {
        "index": info.index,
        "name": info.name,
        "device_id": info.device_id,
        "host_api": info.host_api,
        "max_input_channels": info.max_input_channels,
        "default_samplerate": info.default_samplerate,
        "is_target": is_target,
    }
    if is_target:
        data["supported_rates_at_requested_channels"] = _query_supported_rates(
            info.index, min(settings.audio.channels, info.max_input_channels)
        )
        if test_open:
            ok, detail = _try_open(
                info.index,
                min(settings.audio.channels, info.max_input_channels),
                info.default_samplerate or settings.audio.sample_rate_hz,
            )
            data["open_test"] = {"ok": ok, "detail": detail}
    return data


def format_markdown(report: dict[str, object], wav_path: str | None = None) -> str:
    """把探测结果写成中文 Markdown 能力报告。"""
    lines: list[str] = []
    lines.append("# XVF3800 音频能力探测报告")
    lines.append("")
    lines.append(f"> 生成日期：{report['generated_utc']}；软件版本 v{report['software_version']}")
    lines.append(
        f"> 平台：{report['platform']['system']} {report['platform']['release']} / "
        f"Python {report['platform']['python']}"
    )
    lines.append("")
    lines.append("## 1. 目标设备")
    lines.append("")
    target = report.get("target")
    if target:
        lines.append(f"- 名称：{target['name']}")
        lines.append(f"- PortAudio 索引：{target['index']}")
        lines.append(f"- 主机 API：{target['host_api']}")
        lines.append(f"- 最大输入通道：{target['max_input_channels']}")
        lines.append(f"- 默认采样率：{target['default_samplerate']} Hz")
        rates = target.get("supported_rates_at_requested_channels")
        if rates:
            lines.append(f"- 在理论通道数下可用的采样率：{join_ints(rates)} Hz")
        open_test = target.get("open_test")
        if open_test:
            verdict = "成功" if open_test["ok"] else "失败"
            lines.append(f"- 短时打开测试：{verdict} —— {open_test['detail']}")
    else:
        lines.append(
            f"- **未发现**名称含 `{report['preferred_name_pattern']}` 的输入端点。"
        )
        lines.append(f"- 当前系统共 {len(report['endpoints'])} 个音频输入端点：")
        for ep in report["endpoints"]:
            lines.append(
                f"  - [{ep['index']}] {ep['name']}（{ep['max_input_channels']} 路，"
                f"{ep['default_samplerate']} Hz，{ep['host_api']}）"
            )
    lines.append("")
    lines.append("## 2. 请求的采集参数")
    lines.append("")
    lines.append(f"- 采样率：{report['requested']['sample_rate_hz']} Hz")
    lines.append(f"- 通道数：{report['requested']['channels']}")
    lines.append("")
    lines.append("## 3. 官方通道布局（待验证假设）")
    lines.append("")
    lines.append(
        "依据 Seeed XVF3800 USB FAQ（2026-11 核对）：16 kHz 六通道固件经 USB 提供 "
        "**Ch0 Conference**（处理后）与 **Ch1 ASR**（处理后）两路输出；旧版六通道档位"
        "的原始麦映射记录在 **Ch3–Ch6**（1 基）。"
    )
    lines.append("")
    lines.append("| 通道（1 基） | 官方/待验证角色 |")
    lines.append("|---|---|")
    for index, role in sorted(report["expected_channel_roles"].items()):
        lines.append(f"| {index} | {role} |")
    lines.append("")
    lines.append("> 该表**不是**当前固件的已验证路由。实际通道身份必须由本次实测"
                 "（每路统计 + 固定方位声源）确认后才可写入 channel_map.json。")
    lines.append("")
    lines.append("## 4. 结论")
    lines.append("")
    lines.append(f"- 验证状态：**{report['verification_status']}**")
    lines.append(f"- {report['honesty_note']}")
    if wav_path:
        lines.append(f"- 关联录音：{wav_path}")
    lines.append("")
    return "\n".join(lines)


def join_ints(values: list[int]) -> str:
    return "、".join(str(v) for v in values)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="echomeet-probe-audio", description="EchoMeet 音频端点能力探测（P2/G1，只读）"
    )
    parser.add_argument("--config", default=None, help="TOML 配置文件路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON 而非 Markdown")
    parser.add_argument("--output", default=None, help="把报告写入指定文件")
    parser.add_argument(
        "--test-open",
        action="store_true",
        help="尝试短时打开目标设备（只读 0.1 秒，不落盘、不改配置）",
    )
    args = parser.parse_args(argv)

    try:
        settings = Settings.load(config_path=args.config)
    except Exception as exc:
        print(f"[错误] 配置加载失败：{exc}", file=sys.stderr)
        return 2

    report = build_report(settings, test_open=args.test_open)

    if args.json:
        text = json.dumps(report, ensure_ascii=False, indent=2)
    else:
        text = format_markdown(report)

    print(text)

    output = args.output
    if output is None and not args.json:
        output = f"reports/audio_capability_{report['generated_utc']}.md"
        print(f"\n[提示] 未指定 --output，报告同时写入默认路径：{output}")

    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        content = text if text.endswith("\n") else text + "\n"
        path.write_text(content, encoding="utf-8")
        print(f"[提示] 报告已写入：{path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
