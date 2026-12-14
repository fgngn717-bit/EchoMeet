"""GCC-PHAT 合成验证 CLI（P4/G3 的**合成部分**证据生成）。

用途：在无硬件条件下，用**解析构造的平面波合成信号**批量验证
GCC-PHAT + 多麦融合 + 头动补偿的数学正确性，输出可复查的报告。

**这不是 G3 实机验收**：报告标题与结论都会明确标注"合成验证"。
G3 实机部分需要 G1 通过 + 固定方位声源 + 人工真值。

用法::

    .venv\\Scripts\\python.exe -m echomeet.tools.validate_doa_synthetic
    .venv\\Scripts\\python.exe -m echomeet.tools.validate_doa_synthetic --angles "0,15,-30,45" --noise 500
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

from echomeet import __version__
from echomeet.algorithms.doa.estimator import GccPhatDoaEstimator
from echomeet.algorithms.doa.geometry import SOUND_SPEED_MPS, linear_array
from echomeet.algorithms.doa.synth import synth_multichannel
from echomeet.algorithms.motion.rotating_compensator import RotatingHeadMotionCompensator

FS = 16000


def _parse_angles(text: str) -> list[float]:
    angles = [float(part) for part in text.split(",") if part.strip()]
    if not angles:
        raise ValueError("至少需要一个角度")
    return angles


def run_validation(
    angles: list[float],
    spacing_m: float,
    mic_count: int,
    seconds: float,
    noise_rms: float,
    seed: int,
    with_head_turn: bool,
) -> dict:
    """跑一轮批量验证，返回结构化结果。"""
    geometry = linear_array(spacing_m, mic_count)
    estimator = GccPhatDoaEstimator(frame_samples=1024)
    estimator.configure(geometry, FS)

    rows = []
    errors = []
    for az in angles:
        buffer = synth_multichannel(
            geometry, az, FS, seconds=seconds, noise_rms=noise_rms, seed=seed
        )
        result = estimator.estimate(buffer, 0)
        row: dict = {
            "true_azimuth_deg": az,
            "estimated_azimuth_deg": result.azimuth_deg,
            "valid": result.valid,
            "reliability": result.reliability,
            "error_deg": None,
        }
        if result.valid and result.azimuth_deg is not None:
            err = abs((result.azimuth_deg - az + 180) % 360 - 180)
            row["error_deg"] = round(err, 3)
            errors.append(err)
        rows.append(row)

    head_rows = []
    if with_head_turn:
        comp = RotatingHeadMotionCompensator()
        head_yaw = 30.0
        for az in angles:
            # 世界真值 az；头左转 head_yaw → array 系应测得 az - head_yaw
            array_true = az - head_yaw
            buffer = synth_multichannel(
                geometry, array_true, FS, seconds=seconds, noise_rms=noise_rms, seed=seed + 1
            )
            result = estimator.estimate(buffer, 0)
            mono = int(np.datetime64("now").view("int64") % 1_000_000_000) * 1_000_000
            comp.update_pose(0.0, 0.0, head_yaw, mono - 5_000_000)
            comp_result = comp.compensate(
                result.azimuth_deg if result.azimuth_deg is not None else 0.0, mono
            )
            restored = comp_result.azimuth_head_deg
            head_rows.append(
                {
                    "true_world_azimuth_deg": az,
                    "array_true_deg": round(array_true, 2),
                    "array_measured_deg": result.azimuth_deg,
                    "compensated_head_deg": restored,
                    "error_deg": (
                        round(abs((restored - az + 180) % 360 - 180), 3)
                        if restored is not None
                        else None
                    ),
                    "compensated": comp_result.compensated,
                }
            )

    summary = {
        "angles_tested": len(angles),
        "valid_count": sum(1 for r in rows if r["valid"]),
        "unknown_count": sum(1 for r in rows if not r["valid"]),
        "mean_abs_error_deg": round(float(np.mean(errors)), 3) if errors else None,
        "median_abs_error_deg": round(float(np.median(errors)), 3) if errors else None,
        "max_abs_error_deg": round(float(np.max(errors)), 3) if errors else None,
    }
    return {
        "schema": "echomeet.doa_synthetic_validation/1",
        "generated_date": date.today().isoformat(),
        "software_version": __version__,
        "nature": "SYNTHETIC-ONLY（合成平面波信号；不代表实测能力）",
        "parameters": {
            "sample_rate_hz": FS,
            "spacing_m": spacing_m,
            "mic_count": mic_count,
            "seconds_per_angle": seconds,
            "noise_rms": noise_rms,
            "seed": seed,
            "sound_speed_mps": SOUND_SPEED_MPS,
            "calibration_id": geometry.calibration_id,
        },
        "rows": rows,
        "head_compensation_rows": head_rows,
        "summary": summary,
        "honesty_note": (
            "本报告全部使用合成平面波信号（频域分数时延构造）。"
            "它只验证算法在理想信号上的数学正确性，不构成 G3 实机验收，"
            "不得引用为任何实测定位精度。几何未实测核对（verified=false）。"
        ),
    }


def format_markdown(report: dict) -> str:
    lines = [
        "# GCC-PHAT 合成验证报告（P4/G3 合成部分）",
        "",
        f"> 日期：{report['generated_date']}；软件 v{report['software_version']}",
        f"> 性质：**{report['nature']}**",
        "",
        "## 1. 参数",
        "",
        f"- 采样率：{report['parameters']['sample_rate_hz']} Hz",
        f"- 阵列：{report['parameters']['mic_count']} 麦线性阵，间距 "
        f"{report['parameters']['spacing_m'] * 100:.1f} cm",
        f"- 每角度时长：{report['parameters']['seconds_per_angle']} s；"
        f"噪声 RMS：{report['parameters']['noise_rms']}",
        f"- 标定 ID：`{report['parameters']['calibration_id']}`（合成几何，未实测核对）",
        "",
        "## 2. 逐角度结果",
        "",
        "| 真值方位 | 估计方位 | 误差 | 可靠性 | 有效 |",
        "|---:|---:|---:|---:|:---:|",
    ]
    for row in report["rows"]:
        est = row["estimated_azimuth_deg"]
        rel = row["reliability"]
        lines.append(
            f"| {row['true_azimuth_deg']:+.1f} | "
            f"{f'{est:.2f}' if est is not None else '—'} | "
            f"{f'{row['error_deg']:.2f}' if row['error_deg'] is not None else '—'} | "
            f"{f'{rel:.3f}' if rel is not None else '—'} | "
            f"{'✓' if row['valid'] else '✗（未知）'} |"
        )
    summary = report["summary"]
    lines += [
        "",
        "## 3. 汇总",
        "",
        f"- 有效/未知：{summary['valid_count']}/{summary['unknown_count']}",
        f"- 平均绝对误差：{summary['mean_abs_error_deg']}°",
        f"- 中位绝对误差：{summary['median_abs_error_deg']}°",
        f"- 最大绝对误差：{summary['max_abs_error_deg']}°",
    ]
    if report["head_compensation_rows"]:
        lines += [
            "",
            "## 4. 头动补偿（头左转 30° 后补偿回世界系）",
            "",
            "| 世界真值 | array 真值 | array 实测 | 补偿后 | 误差 |",
            "|---:|---:|---:|---:|---:|",
        ]
        for row in report["head_compensation_rows"]:
            restored = row["compensated_head_deg"]
            lines.append(
                f"| {row['true_world_azimuth_deg']:+.1f} | {row['array_true_deg']:+.2f} | "
                f"{f'{row['array_measured_deg']:.2f}' if row['array_measured_deg'] is not None else '—'} | "
                f"{f'{restored:.2f}' if restored is not None else '—'} | "
                f"{f'{row['error_deg']:.2f}' if row['error_deg'] is not None else '—'} |"
            )
    lines += [
        "",
        "## 5. 诚实性声明",
        "",
        f"> {report['honesty_note']}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GCC-PHAT 合成验证（P4/G3 合成部分）")
    parser.add_argument(
        "--angles",
        default="0,10,-15,25,-35,45,-60,70",
        help="逗号分隔的真值方位角列表（度）",
    )
    parser.add_argument("--spacing", type=float, default=0.04, help="阵列间距（米）")
    parser.add_argument("--mics", type=int, default=4, help="麦克风数量")
    parser.add_argument("--seconds", type=float, default=0.4, help="每角度信号时长")
    parser.add_argument("--noise", type=float, default=200.0, help="噪声 RMS（int16 量级）")
    parser.add_argument("--seed", type=int, default=20261120, help="随机种子")
    parser.add_argument("--no-head", action="store_true", help="跳过头动补偿验证")
    parser.add_argument("--output", default=None, help="报告输出目录（默认 reports/）")
    parser.add_argument("--json", action="store_true", help="同时输出 JSON")
    args = parser.parse_args(argv)

    try:
        angles = _parse_angles(args.angles)
    except ValueError as exc:
        print(f"[参数错误] {exc}")
        return 2

    report = run_validation(
        angles=angles,
        spacing_m=args.spacing,
        mic_count=args.mics,
        seconds=args.seconds,
        noise_rms=args.noise,
        seed=args.seed,
        with_head_turn=not args.no_head,
    )

    markdown = format_markdown(report)
    print(markdown)

    out_dir = Path(args.output) if args.output else Path("reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "doa_synthetic_validation.md"
    md_path.write_text(markdown + "\n", encoding="utf-8")
    print(f"[提示] 报告已写入：{md_path}")
    if args.json:
        json_path = out_dir / "doa_synthetic_validation.json"
        json_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[提示] JSON 已写入：{json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
