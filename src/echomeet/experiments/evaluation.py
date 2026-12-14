"""DOA 评测（P6/G5）。

**G5 第 5 条要求的落点**：DOA 评测必须区分"有真值数据"与"未标注推测"，
禁止把未标注图线当精度结论。

因此本模块的 API 强制两段式：

1. :func:`evaluate_doa` 要求显式传入 :class:`GroundTruthInfo`。若
   ``labeled=False``，它**不会**计算任何误差统计，而是返回
   ``DoaEvaluation(labeled=False, ...)``，其中所有误差字段为 ``None``，
   并带明确说明文字。
2. 报告生成 :func:`format_evaluation_report` 在未标注时**首行即写明
   "未标注，不作为精度结论"**。

角度误差约定：方位角用**圆周差**（环绕 [-180,180)），即 179° 与 −179° 差 2°
而不是 358°。线性阵输出限 [-90, 90]，比较真值时也按此约定处理。
"""

from __future__ import annotations

import csv
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from echomeet.core.angles import wrap180
from echomeet.core.events import EventEnvelope, EventType
from echomeet.experiments.manifest import GroundTruthInfo


@dataclass
class EvaluationRow:
    """一行评测数据（一个真值方位下的多次估计）。"""

    true_azimuth_deg: float
    estimates: list[float] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.estimates)

    def errors(self) -> list[float]:
        """逐次估计的绝对误差（圆周差）。"""
        return [abs(wrap180(est - self.true_azimuth_deg)) for est in self.estimates]

    def mean_abs_error(self) -> float | None:
        errs = self.errors()
        return statistics.fmean(errs) if errs else None

    def bias(self) -> float | None:
        """平均有符号偏差（正值 = 系统性偏左）。"""
        if not self.estimates:
            return None
        signed = [wrap180(est - self.true_azimuth_deg) for est in self.estimates]
        return statistics.fmean(signed)

    def std_dev(self) -> float | None:
        errs = self.errors()
        if len(errs) < 2:
            return None
        return statistics.stdev(errs)


@dataclass
class DoaEvaluation:
    """评测结果。

    ``labeled=False`` 时 ``mean_abs_error_deg`` 等字段必须为 ``None`` ——
    这是"未标注就不许报精度"的类型级保障。
    """

    labeled: bool
    ground_truth_source: str = ""
    rows: list[EvaluationRow] = field(default_factory=list)
    mean_abs_error_deg: float | None = None
    median_abs_error_deg: float | None = None
    max_abs_error_deg: float | None = None
    mean_bias_deg: float | None = None
    total_estimates: int = 0
    note: str = ""

    @property
    def is_precision_conclusion(self) -> bool:
        """是否可当作精度结论使用。未标注数据一律为 False。"""
        return self.labeled and self.mean_abs_error_deg is not None


def evaluate_doa(
    envelopes: list[EventEnvelope],
    ground_truth: GroundTruthInfo,
    *,
    true_azimuth_lookup: dict[str, float] | None = None,
    algorithm_filter: str | None = None,
) -> DoaEvaluation:
    """评测 DOA 事件与真值的偏差。

    参数：
        envelopes：事件流（通常来自一次实验的 events.jsonl）
        ground_truth：真值标注状态。**未标注则不做任何误差统计**
        true_azimuth_lookup：``event_id -> 真值方位``。若为 None 且
            ``ground_truth.labeled`` 为真，则退回使用
            payload 里的 ``true_azimuth_deg``（若存在）。
        algorithm_filter：只评测指定 algorithm 的事件（如 "gcc-phat"）

    返回：
        :class:`DoaEvaluation`。未标注时所有误差字段为 None。
    """
    doa_events = [
        e
        for e in envelopes
        if e.event_type is EventType.DOA_ESTIMATE and getattr(e.payload, "valid", False)
    ]
    if algorithm_filter:
        doa_events = [
            e
            for e in doa_events
            if getattr(e.payload, "algorithm", "") == algorithm_filter
        ]

    if not ground_truth.labeled:
        return DoaEvaluation(
            labeled=False,
            ground_truth_source=ground_truth.source,
            total_estimates=len(doa_events),
            note=(
                "本实验无人工标注真值，**不做任何误差统计**。"
                "事件流中的方位估计可以用于观察趋势与稳定性，"
                "但不能作为精度结论引用。"
            ),
        )

    # 有真值：按真值方位分组统计
    grouped: dict[float, EvaluationRow] = {}
    unpaired = 0
    for envelope in doa_events:
        true_az = None
        if true_azimuth_lookup is not None:
            true_az = true_azimuth_lookup.get(envelope.event_id)
        else:
            true_az = getattr(envelope.payload, "true_azimuth_deg", None)
        if true_az is None:
            unpaired += 1
            continue
        key = float(round(float(true_az), 6))
        grouped.setdefault(key, EvaluationRow(true_azimuth_deg=key)).estimates.append(
            float(envelope.payload.azimuth_deg)
        )

    rows = [grouped[k] for k in sorted(grouped)]
    all_errors = [err for row in rows for err in row.errors()]
    biases = [
        wrap180(est - row.true_azimuth_deg) for row in rows for est in row.estimates
    ]

    if not all_errors:
        return DoaEvaluation(
            labeled=True,
            ground_truth_source=ground_truth.source,
            rows=rows,
            total_estimates=len(doa_events),
            note=(
                f"有真值标注但未能配对任何估计事件"
                f"（未配对 {unpaired} 条）；请检查 true_azimuth 映射。"
            ),
        )

    note = f"基于 {len(all_errors)} 次估计、{len(rows)} 个真值方位。"
    if unpaired:
        note += f"另有 {unpaired} 条事件因缺真值未参与统计。"
    if ground_truth.note:
        note += f" 真值说明：{ground_truth.note}"

    return DoaEvaluation(
        labeled=True,
        ground_truth_source=ground_truth.source,
        rows=rows,
        mean_abs_error_deg=statistics.fmean(all_errors),
        median_abs_error_deg=statistics.median(all_errors),
        max_abs_error_deg=max(all_errors),
        mean_bias_deg=statistics.fmean(biases),
        total_estimates=len(doa_events),
        note=note,
    )


def write_evaluation_csv(evaluation: DoaEvaluation, path: Path | str) -> Path:
    """把逐方位统计写成 CSV。未标注时只写表头 + 说明行。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "true_azimuth_deg",
                "n",
                "mean_abs_error_deg",
                "bias_deg",
                "std_dev_deg",
                "labeled",
            ]
        )
        for row in evaluation.rows:
            mean_err = row.mean_abs_error()
            bias = row.bias()
            std = row.std_dev()
            writer.writerow(
                [
                    f"{row.true_azimuth_deg:.2f}",
                    row.count,
                    "" if mean_err is None else f"{mean_err:.3f}",
                    "" if bias is None else f"{bias:+.3f}",
                    "" if std is None else f"{std:.3f}",
                    int(evaluation.labeled),
                ]
            )
        if not evaluation.labeled:
            writer.writerow([])
            writer.writerow(["未标注真值：不做误差统计，不作为精度结论"])
    return path


def format_evaluation_report(
    evaluation: DoaEvaluation, *, title: str = "DOA 评测报告"
) -> str:
    """生成 Markdown 报告。

    未标注时**开头就写明**，不允许读者误读为精度结论。
    """
    lines = [f"# {title}", ""]

    if not evaluation.labeled:
        lines += [
            "> ⚠ **本实验未标注真值：以下不含任何误差统计，不作为精度结论引用。**",
            "",
            f"- 事件流中的有效方位估计：{evaluation.total_estimates} 条",
            f"- 说明：{evaluation.note}",
            "",
            "## 可以怎么用这份数据",
            "",
            "- 观察方向估计随时间的**稳定性与抖动幅度**（同一静止声源的方差）；",
            "- 检查头动补偿前后是否出现跳变；",
            "- 排查异常值/失效帧比例。",
            "",
            "## 不可以怎么用",
            "",
            "- 不能写成「平均误差 X°」或「实测精度 X°」；",
            "- 不能与他系统做精度对比。",
            "",
            "如需精度结论，请补做**固定方位声源**实验并人工标注真值后重跑评测。",
            "",
        ]
        return "\n".join(lines)

    lines += [
        f"- 真值来源：{evaluation.ground_truth_source or '未注明'}",
        f"- 参与统计的估计次数：{evaluation.total_estimates - _unpaired_count(evaluation)}",
        f"- 真值方位数：{len(evaluation.rows)}",
        "",
        "## 总体指标（有真值）",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 平均绝对误差 | {_fmt(evaluation.mean_abs_error_deg)}° |",
        f"| 中位绝对误差 | {_fmt(evaluation.median_abs_error_deg)}° |",
        f"| 最大绝对误差 | {_fmt(evaluation.max_abs_error_deg)}° |",
        f"| 平均偏差（有符号） | {_fmt_signed(evaluation.mean_bias_deg)}° |",
        "",
        f"> {evaluation.note}",
        "",
        "## 逐方位明细",
        "",
        "| 真值方位 | n | 平均绝对误差 | 偏差 | 标准差 |",
        "|---:|---:|---:|---:|---:|",
    ]
    for row in evaluation.rows:
        mean_err = row.mean_abs_error()
        bias = row.bias()
        std = row.std_dev()
        lines.append(
            f"| {row.true_azimuth_deg:+.2f}° | {row.count} | "
            f"{_fmt(mean_err)}° | {_fmt_signed(bias)}° | {_fmt(std)}° |"
        )
    lines.append("")
    return "\n".join(lines)


def _unpaired_count(evaluation: DoaEvaluation) -> int:
    paired = sum(row.count for row in evaluation.rows)
    return max(0, evaluation.total_estimates - paired)


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def _fmt_signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"
