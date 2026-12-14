"""IMU 姿态录制 CSV CLI（P3/G2）。

用法：
    python -m echomeet.tools.record_imu_csv --port COM3 --seconds 30
    python -m echomeet.tools.record_imu_csv --port COM3 --seconds 30 --scenario left-right
    python -m echomeet.tools.record_imu_csv --port COM3 --seconds 30 --output data/imu.csv

三个实测场景（路线图 P3 要求）：
    --scenario still        静止（用于漂移观测）
    --scenario left-right  缓慢左右转动
    --scenario return      回到初始正前方（验证归零一致性）

输出 CSV 列：
    host_monotonic_ns, utc_iso, t_rel_s, roll_deg, pitch_deg, yaw_deg,
    head_yaw_deg, gyro_wx_dps, gyro_wy_dps, gyro_wz_dps, source

CSV 中 ``source`` 列固定写 ``live``；``head_yaw_deg`` 是经装配方向 + 软件归零
后的头部相对角（未经装配实测核对前，其含义见报告说明）。
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

from echomeet.core.settings import ImuSettings, Settings
from echomeet.core.timebase import now_monotonic_ns
from echomeet.devices.imu.calibration import measure_drift, unwrap_sequence
from echomeet.devices.imu.serial_reader import Wt901cImuStream

SCENARIOS = {
    "still": "静止不动（漂移观测）",
    "left-right": "缓慢向左/向右转动",
    "return": "回到初始正前方",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="echomeet-record-imu-csv", description="EchoMeet IMU 姿态录制（P3/G2）"
    )
    parser.add_argument("--config", default=None, help="TOML 配置文件路径")
    parser.add_argument("--port", default=None, help="串口名（缺省取配置）")
    parser.add_argument("--baudrate", type=int, default=None, help="波特率（缺省取配置）")
    parser.add_argument("--seconds", type=float, default=30.0, help="录制时长（秒）")
    parser.add_argument("--output", default=None, help="CSV 输出路径")
    parser.add_argument(
        "--scenario", choices=sorted(SCENARIOS), default="still", help="实测场景标签"
    )
    parser.add_argument(
        "--zero",
        action="store_true",
        help="录制前做软件归零（采集静止样本求圆周均值，不写设备寄存器）",
    )
    parser.add_argument("--timeout", type=float, default=1.0, help="单次读取超时（秒）")
    args = parser.parse_args(argv)

    try:
        settings = Settings.load(config_path=args.config)
    except Exception as exc:
        print(f"[错误] 配置加载失败：{exc}", file=sys.stderr)
        return 2

    port = args.port or settings.imu.port.strip()
    if not port:
        print(
            "[错误] 未指定串口：请用 --port COMx 指定，或在配置 [devices.imu] port 中填写。",
            file=sys.stderr,
        )
        return 2
    baudrate = args.baudrate or settings.imu.baudrate

    stream = Wt901cImuStream()
    try:
        stream.open(ImuSettings(port=port, baudrate=baudrate))
    except Exception as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 3

    rows: list[dict[str, object]] = []
    yaws: list[float] = []
    stamps: list[float] = []

    try:
        if args.zero:
            print("[提示] 采集归零样本（请保持设备静止、面向正前方）…")
            stream.begin_zero_capture()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                sample = stream.read_sample(args.timeout)
                if sample is not None:
                    stream.add_zero_sample(sample.yaw_deg)
            stream.zero_heading()
            print(f"[提示] {stream.zero_calibration.describe()}")

        started = time.monotonic()
        deadline = started + args.seconds
        print(
            f"[提示] 录制中（场景：{SCENARIOS[args.scenario]}，"
            f"{args.seconds:.0f}s）。请按提示动作。"
        )
        while time.monotonic() < deadline:
            result = stream.read_result(args.timeout)
            if result is None:
                continue
            gyro = result.sample.gyro_dps
            rows.append(
                {
                    "host_monotonic_ns": result.host_monotonic_ns,
                    "utc_iso": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    "t_rel_s": round(time.monotonic() - started, 6),
                    "roll_deg": round(result.sample.roll_deg, 4),
                    "pitch_deg": round(result.sample.pitch_deg, 4),
                    "yaw_deg": round(result.sample.yaw_deg, 4),
                    "head_yaw_deg": round(result.head_yaw_deg, 4),
                    "gyro_wx_dps": round(gyro[0], 4) if gyro else "",
                    "gyro_wy_dps": round(gyro[1], 4) if gyro else "",
                    "gyro_wz_dps": round(gyro[2], 4) if gyro else "",
                    "source": "live",
                }
            )
            yaws.append(result.sample.yaw_deg)
            stamps.append(time.monotonic() - started)
    except Exception as exc:
        print(f"[失败] 录制中断：{exc}", file=sys.stderr)
        return 3
    finally:
        stats = stream.stats
        stream.close()

    output = Path(args.output or f"recordings/imu-{args.scenario}-{date.today().isoformat()}.csv")
    output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else [
        "host_monotonic_ns", "utc_iso", "t_rel_s", "roll_deg", "pitch_deg",
        "yaw_deg", "head_yaw_deg", "gyro_wx_dps", "gyro_wy_dps", "gyro_wz_dps", "source",
    ]
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"[完成] 写入 {len(rows)} 行 -> {output}")
    print(f"[统计] {stats.describe()}")
    if rows and args.scenario == "still":
        try:
            drift = measure_drift(yaws, stamps)
            print(f"[漂移] {drift.describe()}")
        except ValueError as exc:
            print(f"[漂移] 无法计算：{exc}")
    if rows:
        unwrapped = unwrap_sequence(yaws)
        print(f"[累计转角] {unwrapped[-1] - unwrapped[0]:+.2f}°（展开后）")
    print(
        "[说明] 装配方向与磁漂移结论仍需按 docs/02 的 H-IMU-01 三场景实测记录填写，"
        "本 CSV 只是原始采样证据。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
