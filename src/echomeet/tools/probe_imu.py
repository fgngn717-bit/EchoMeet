"""IMU 串口探测 CLI（P3/G2，只读）。

用法：
    python -m echomeet.tools.probe_imu                  # 枚举串口 + 给出接入指引
    python -m echomeet.tools.probe_imu --port COM3 --seconds 5
    python -m echomeet.tools.probe_imu --port COM3 --seconds 5 --output reports/imu_probe.md

行为：
- 不指定 ``--port``：仅枚举串口，输出候选端口与接入核对清单，退出码 0；
- 指定 ``--port``：打开串口**只读**解析若干秒，报告姿态范围、帧统计、
  校验错误数与更新率。不写任何设备寄存器。

退出码：0 = 探测完成；2 = 参数/配置错误；3 = 串口打开或读取失败。
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from pathlib import Path

from echomeet import __version__
from echomeet.core.settings import ImuSettings, Settings
from echomeet.devices.imu.calibration import unwrap_sequence
from echomeet.devices.imu.serial_reader import Wt901cImuStream, list_serial_ports

#: 接入前必须人工核对的清单（写入报告，避免"接上就测"的错误操作）
WIRING_CHECKLIST = [
    "电平：WT901C **-TTL** 版为 TTL 电平，必须经 USB-TTL 转接板接 PC，不得直连 RS-232 电平口",
    "接线：模块 TX → 转接板 RX；模块 RX → 转接板 TX；GND 必须共地",
    "供电：电压按具体产品说明（常见 3.3–5 V）；不要给 3.3 V-only 板灌 5 V",
    "波特率：默认 115200；实际值须与出厂/上次配置一致（不一致会读到乱码）",
    "安装方向：先记录芯片 X/Y/Z 与头部前后左右的对应关系，再谈 yaw 补偿",
    "归零方式：本工具只做软件归零（本地减偏移），不写设备寄存器",
]


def probe_ports() -> list[dict[str, str]]:
    try:
        return list_serial_ports()
    except Exception as exc:
        print(f"[错误] 串口枚举失败：{exc}", file=sys.stderr)
        return []


def probe_stream(port: str, baudrate: int, seconds: float, timeout: float = 1.0) -> dict:
    """打开串口只读解析若干秒，返回结构化探测结果。"""
    stream = Wt901cImuStream()
    settings = ImuSettings(port=port, baudrate=baudrate)
    stream.open(settings)

    rolls: list[float] = []
    pitches: list[float] = []
    yaws: list[float] = []
    stamps: list[float] = []
    started = time.monotonic()

    try:
        while time.monotonic() - started < seconds:
            sample = stream.read_sample(timeout)
            if sample is None:
                continue
            rolls.append(sample.roll_deg)
            pitches.append(sample.pitch_deg)
            yaws.append(sample.yaw_deg)
            stamps.append(time.monotonic() - started)
    finally:
        stats = stream.stats
        stream.close()

    elapsed = max(time.monotonic() - started, 1e-9)
    result: dict = {
        "port": port,
        "baudrate": baudrate,
        "requested_seconds": seconds,
        "elapsed_seconds": round(elapsed, 3),
        "samples": len(yaws),
        "sample_rate_hz": round(len(yaws) / elapsed, 2),
        "parser": {
            "frames_ok": stats.parser.frames_ok,
            "checksum_errors": stats.parser.checksum_errors,
            "bytes_read": stats.bytes_read,
            "read_timeouts": stats.read_timeouts,
        },
        "range": None,
        "unwrapped_turn_deg": None,
    }
    if yaws:
        result["range"] = {
            "roll": [round(min(rolls), 3), round(max(rolls), 3)],
            "pitch": [round(min(pitches), 3), round(max(pitches), 3)],
            "yaw": [round(min(yaws), 3), round(max(yaws), 3)],
        }
        unwrapped = unwrap_sequence(yaws)
        result["unwrapped_turn_deg"] = round(unwrapped[-1] - unwrapped[0], 3)
    return result


def format_markdown(result: dict | None, ports: list[dict[str, str]]) -> str:
    lines = [
        "# WT901C-TTL 串口探测报告",
        "",
        f"> 日期：{date.today().isoformat()}；软件 v{__version__}",
        "",
        "## 1. 接入前人工核对清单",
        "",
    ]
    lines.extend(f"- {item}" for item in WIRING_CHECKLIST)
    lines.append("")
    lines.append("## 2. 当前可用串口")
    lines.append("")
    if ports:
        lines.append("| 端口 | 描述 | 硬件 ID |")
        lines.append("|---|---|---|")
        for port in ports:
            lines.append(
                f"| {port['device']} | {port['description'] or '（无）'} | "
                f"{port['hwid'] or '（无）'} |"
            )
    else:
        lines.append("- **未枚举到任何串口**（设备未接入或驱动未安装）。")
    lines.append("")
    lines.append("## 3. 解析结果")
    lines.append("")
    if result is None:
        lines.append("- 未指定 `--port`，本次只做枚举，**未读取任何姿态数据**。")
        lines.append("- G2 结论：**PENDING_HARDWARE**（未打开串口，无实测证据）。")
    else:
        lines.append(f"- 端口：`{result['port']}` @ {result['baudrate']} baud")
        lines.append(f"- 采集时长：{result['elapsed_seconds']} s")
        lines.append(f"- 姿态帧数：{result['samples']}（约 {result['sample_rate_hz']} Hz）")
        parser = result["parser"]
        lines.append(
            f"- 解析统计：正常帧 {parser['frames_ok']}，校验错 {parser['checksum_errors']}，"
            f"读取字节 {parser['bytes_read']}，读取超时 {parser['read_timeouts']}"
        )
        rng = result.get("range")
        if rng:
            lines.append(
                f"- roll 范围：{rng['roll'][0]}° ~ {rng['roll'][1]}°；"
                f"pitch 范围：{rng['pitch'][0]}° ~ {rng['pitch'][1]}°；"
                f"yaw 范围：{rng['yaw'][0]}° ~ {rng['yaw'][1]}°"
            )
            lines.append(f"- 展开后累计转角：{result['unwrapped_turn_deg']}°")
        else:
            lines.append("- **未解析到任何角度帧**：请核对波特率、接线与输出内容配置。")
        ok = result["samples"] > 0
        lines.append("")
        lines.append(
            "- 结论：" + ("解析可用（**仍需三步实测核对方向**）" if ok else "解析失败")
        )
        lines.append(
            "- 注意：单次探测通过 ≠ G2 通过。G2 还要求静止/左右转/回位的方向一致性、"
            "漂移观测与安全释放串口。"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="echomeet-probe-imu", description="EchoMeet WT901C-TTL 串口探测（P3/G2，只读）"
    )
    parser.add_argument("--config", default=None, help="TOML 配置文件路径")
    parser.add_argument("--port", default=None, help="串口名，如 COM3（缺省则只枚举）")
    parser.add_argument("--baudrate", type=int, default=None, help="波特率（默认取配置）")
    parser.add_argument("--seconds", type=float, default=3.0, help="读取时长（秒）")
    parser.add_argument("--output", default=None, help="报告输出路径（Markdown）")
    args = parser.parse_args(argv)

    try:
        settings = Settings.load(config_path=args.config)
    except Exception as exc:
        print(f"[错误] 配置加载失败：{exc}", file=sys.stderr)
        return 2

    ports = probe_ports()
    port = args.port or settings.imu.port.strip()
    baudrate = args.baudrate or settings.imu.baudrate

    result = None
    if port:
        try:
            result = probe_stream(port, baudrate, args.seconds)
        except Exception as exc:
            print(f"[失败] {exc}", file=sys.stderr)
            print(
                "\n[说明] 打开/读取失败属正常的未接入路径。请先核对 TTL 电平、接线、"
                "波特率与端口占用，再重试。",
                file=sys.stderr,
            )
            return 3

    text = format_markdown(result, ports)
    print(text)

    output = args.output or f"reports/imu_probe_{date.today().isoformat()}.md"
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    print(f"[提示] 报告已写入：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
