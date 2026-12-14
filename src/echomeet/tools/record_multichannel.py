"""多通道录制与通道统计 CLI（P2/G1）。

用法：
    python -m echomeet.tools.record_multichannel --seconds 5
    python -m echomeet.tools.record_multichannel --seconds 5 --channels 6 --rate 16000
    python -m echomeet.tools.record_multichannel --seconds 5 --device "XVF3800" \
        --label "0度正前方" --write-channel-map

产物：
- WAV 原始录音（PCM int16，多通道交织）；
- 每路 RMS/峰值/静音率/相关性表格（终端 + Markdown 报告）；
- 可选 ``configs/channel_map.json``（**仅在用户显式提供通道角色时**写入，
  未提供角色则写 ``unconfirmed``，绝不猜测）。

诚实性：本工具不会因为"录到了 6 路"就宣称 G1 通过。G1 需要：
(1) 四路独立原始麦证据；(2) 固定方位声源确认通道顺序与阵列前向。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from echomeet import __version__
from echomeet.core.settings import Settings
from echomeet.devices.audio.probe import EXPECTED_CHANNEL_ROLES
from echomeet.devices.audio.recorder import SoundDeviceMultichannelRecorder


def _parse_roles(spec: str | None, channels: int) -> dict[int, str]:
    """解析 ``--roles "1=processed,2=processed,3=raw,4=raw,5=raw,6=raw"``。

    未提供时全部标记为 ``unconfirmed``。
    """
    roles: dict[int, str] = {i + 1: "unconfirmed" for i in range(channels)}
    if not spec:
        return roles
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            raise ValueError(f"--roles 片段非法（应为 N=角色）：{chunk}")
        key, value = chunk.split("=", 1)
        try:
            index = int(key.strip())
        except ValueError as exc:
            raise ValueError(f"--roles 通道号非法：{key}") from exc
        if not 1 <= index <= channels:
            raise ValueError(f"--roles 通道号越界：{index}（共 {channels} 路）")
        roles[index] = value.strip()
    return roles


def build_channel_map(
    *,
    channels: int,
    sample_rate_hz: int,
    device_name: str,
    roles: dict[int, str],
    geometry_verified: bool = False,
    front_direction_verified: bool = False,
    notes: str = "",
) -> dict[str, object]:
    """构造 channel_map.json 内容。

    只有 ``roles`` 全部为实测确认值且 ``geometry_verified``/``front_direction_verified``
    都为 True 时，``verified`` 才为 True；否则明确写 False 并在报告中标注待验证。
    """
    all_roles_confirmed = all(role != "unconfirmed" for role in roles.values())
    verified = bool(all_roles_confirmed and geometry_verified and front_direction_verified)
    return {
        "schema": "echomeet.channel_map/1",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "software_version": __version__,
        "device": {"name": device_name},
        "sample_rate_hz": sample_rate_hz,
        "channel_count": channels,
        "channel_index_base": 1,
        "verified": verified,
        "geometry_verified": geometry_verified,
        "front_direction_verified": front_direction_verified,
        "channels": [
            {
                "index_1based": index,
                "index_0based": index - 1,
                "role": roles.get(index, "unconfirmed"),
                "expected_role_reference": EXPECTED_CHANNEL_ROLES.get(
                    index, "无官方参考（超出 6 通道）"
                ),
            }
            for index in range(1, channels + 1)
        ],
        "notes": notes,
        "honesty_note": (
            "verified=false 表示通道角色/几何/前向尚未全部实测确认；"
            "此文件不得作为四路原始麦已通过的证据。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="echomeet-record-multichannel",
        description="EchoMeet 多通道录制与通道统计（P2/G1）",
    )
    parser.add_argument("--config", default=None, help="TOML 配置文件路径")
    parser.add_argument("--seconds", type=float, default=5.0, help="录制时长（秒）")
    parser.add_argument("--channels", type=int, default=None, help="覆盖配置的通道数")
    parser.add_argument("--rate", type=int, default=None, help="覆盖配置的采样率")
    parser.add_argument("--device", default=None, help="设备名称/ID 片段（默认按配置匹配）")
    parser.add_argument("--output", default=None, help="WAV 输出路径")
    parser.add_argument("--report", default=None, help="Markdown 报告输出路径")
    parser.add_argument(
        "--roles",
        default=None,
        help='通道角色，例如 "1=processed/conference,2=processed/asr,3=raw,4=raw,5=raw,6=raw"',
    )
    parser.add_argument(
        "--write-channel-map",
        action="store_true",
        help="写 configs/channel_map.json（未确认角色时为 verified=false）",
    )
    parser.add_argument("--label", default="", help="本次录制的场景标签（写入报告）")
    args = parser.parse_args(argv)

    try:
        settings = Settings.load(config_path=args.config)
    except Exception as exc:
        print(f"[错误] 配置加载失败：{exc}", file=sys.stderr)
        return 2

    audio_settings = settings.audio
    if args.channels is not None or args.rate is not None:
        from dataclasses import replace

        audio_settings = replace(
            audio_settings,
            channels=args.channels if args.channels is not None else audio_settings.channels,
            sample_rate_hz=args.rate if args.rate is not None else audio_settings.sample_rate_hz,
        )

    try:
        roles = _parse_roles(args.roles, audio_settings.channels)
    except ValueError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    recorder = SoundDeviceMultichannelRecorder(audio_settings)
    try:
        result = recorder.record_detailed(
            seconds=args.seconds,
            device_hint=args.device,
            output_path=args.output,
        )
    except Exception as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        print(
            "\n[说明] 录制失败不等于流程错误：若本机未接入 XVF3800 或仅提供处理后输出，"
            "请先运行 probe_audio 记录端点能力，并按 docs/02 的 P2 阻塞流程处理。",
            file=sys.stderr,
        )
        return 3

    print(result.report_markdown())

    report_path = Path(args.report or f"reports/audio_capability_{date.today().isoformat()}.md")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    header = [
        "# XVF3800 多通道录制记录",
        "",
        f"> 日期：{date.today().isoformat()}；软件 v{__version__}",
        f"> 场景标签：{args.label or '（未标注）'}",
        "",
        "## 录制结果",
        "",
        result.report_markdown(),
        "",
        "## 通道角色",
        "",
        "| 通道 | 本次声明角色 | 官方参考 |",
        "|---|---|---|",
    ]
    for index in range(1, audio_settings.channels + 1):
        header.append(
            f"| {index} | {roles.get(index, 'unconfirmed')} | "
            f"{EXPECTED_CHANNEL_ROLES.get(index, '无官方参考')} |"
        )
    header.append("")
    header.append(
        "> 通道角色为本次人工声明，G1 仍需固定方位声源试验确认阵列前向与顺序。"
    )
    header.append("")
    report_path.write_text("\n".join(header), encoding="utf-8")
    print(f"[提示] 报告已写入：{report_path}")

    if args.write_channel_map:
        channel_map = build_channel_map(
            channels=audio_settings.channels,
            sample_rate_hz=result.sample_rate_hz,
            device_name=result.device_name,
            roles=roles,
            notes=f"来自 {result.wav_path.name}",
        )
        map_path = settings.project_root / "configs" / "channel_map.json"
        map_path.write_text(
            json.dumps(channel_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[提示] channel_map 已写入：{map_path}（verified={channel_map['verified']}）")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
