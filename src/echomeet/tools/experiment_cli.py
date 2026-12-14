"""实验记录与回放 CLI（P6/G5）。

子命令：

- ``record``    —— 录制一次实验（默认不落盘音视频，除非显式给授权）
- ``list``      —— 列出实验目录
- ``show``      —— 显示某实验的 manifest 与完整性复查结果
- ``replay``    —— 同步回放某实验（打印事件序列与统计）
- ``evaluate``  —— 对某实验做 DOA 评测（区分真值/未标注）

诚实性：
- 未授权时 ``record`` **不会**创建音视频文件，并在输出中明示；
- ``evaluate`` 未标注真值时**不输出任何误差数字**，只输出说明；
- ``show`` 会复查 SHA-256，发现篡改立即报错。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from echomeet.core.session import SessionManager
from echomeet.core.status import SourceMode
from echomeet.experiments.evaluation import (
    evaluate_doa,
    format_evaluation_report,
    write_evaluation_csv,
)
from echomeet.experiments.manifest import GroundTruthInfo
from echomeet.experiments.service import ExperimentService
from echomeet.sources.bus import EventBus
from echomeet.sources.replay_scheduler import ReplayScheduler


def _service(root: Path) -> ExperimentService:
    sessions = SessionManager()
    bus = EventBus(sessions)
    return ExperimentService(root, sessions, bus)


def cmd_record(args: argparse.Namespace) -> int:
    service = _service(Path(args.root))
    sessions = service._sessions  # noqa: SLF001 - CLI 单用途
    session = sessions.start_session(mode=SourceMode.SIMULATED)
    recorder = service.start_experiment(
        experiment_id=args.experiment_id,
        research_mode=args.research_mode,
        recording_authorized=args.authorized,
        calibrations={"doa": args.calibration} if args.calibration else None,
        parameters={"note": args.note} if args.note else None,
        ground_truth=GroundTruthInfo(
            labeled=args.ground_truth_labeled,
            source=args.ground_truth_source or "",
            note=args.note or "",
        ),
    )
    print(f"[实验] {recorder.experiment_id} 已开始：{recorder.state.describe()}")

    # 合成一段事件流用于演示录制链路（真实设备接入后由总线驱动）
    from echomeet.core.events import DoaPayload, EventEnvelope, EventType
    from echomeet.core.timebase import TimeDomain, now_utc

    for i in range(args.events):
        recorder.record_event(
            EventEnvelope(
                event_id=f"demo-{i:04d}",
                session_id=session.session_id,
                sequence=i,
                event_type=EventType.DOA_ESTIMATE,
                source_mode=SourceMode.SIMULATED,
                source_id="cli-demo",
                monotonic_ns=time.monotonic_ns(),
                time_domain=TimeDomain.HOST_MONOTONIC,
                utc=now_utc(),
                payload=DoaPayload(
                    azimuth_deg=float(args.azimuth),
                    valid=True,
                    algorithm="demo",
                    reliability=0.9,
                ),
            )
        )

    manifest = service.stop_experiment()
    print(f"[实验] 已结束：事件 {manifest.event_count} 条，时长 {manifest.duration_ms} ms")
    print(f"[实验] manifest：{recorder.directory / 'manifest.json'}")
    for entry in manifest.files:
        print(f"  - {entry.path}（{entry.kind}）sha256={entry.sha256[:16]}… {entry.bytes} B")
    if not manifest.audio_video_persistence_allowed():
        print("[实验] 未开启科研模式/未获得授权：未持久化任何音视频（符合预期）")
    problems = manifest.verify_files(recorder.directory)
    if problems:
        print("[错误] 文件完整性复查失败：")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("[实验] 文件完整性复查通过（SHA-256 一致）")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    service = _service(Path(args.root))
    entries = service.list_experiments()
    if not entries:
        print("（还没有任何实验记录）")
        return 0
    print(f"{'实验 ID':<24} {'会话':<14} {'事件':>6} {'真值':>5} {'音频':>5}  创建时间")
    for entry in entries:
        print(
            f"{entry.experiment_id:<24} {entry.session_id[:12]:<14} "
            f"{entry.event_count:>6} {'有' if entry.ground_truth_labeled else '无':>5} "
            f"{'有' if entry.audio_persisted else '无':>5}  {entry.created_utc}"
        )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    service = _service(Path(args.root))
    manifest = service.load_manifest(args.experiment_id)
    if manifest is None:
        print(f"[错误] 找不到实验 {args.experiment_id}")
        return 1
    print(json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2))
    problems = service.verify(args.experiment_id)
    if problems:
        print("\n[错误] 完整性复查失败：")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\n[完整性] 全部文件 SHA-256 一致，未被改动")
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    service = _service(Path(args.root))
    sessions = service._sessions  # noqa: SLF001
    session = sessions.start_session(mode=SourceMode.REPLAY)
    scheduler = service.open_replay(args.experiment_id)
    scheduler.bind(session)
    scheduler.start()
    bus = EventBus(sessions)
    published: list[str] = []
    bus.subscribe(lambda env: published.append(env.event_id))

    wall = time.monotonic_ns()
    steps = max(1, int(args.seconds * 20))
    for _ in range(steps):
        scheduler.tick(bus, wall_ns=wall)
        wall += 50_000_000
        if args.speed != 1.0:
            scheduler.set_speed(args.speed)
        if scheduler.status.state.value == "finished":
            break
    print(f"[回放] {scheduler.status.describe()}")
    print(f"[回放] 发布事件 {len(published)} 条：{published[:10]}")
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    from echomeet.sources.replay import load_recording

    service = _service(Path(args.root))
    events_path = Path(args.root) / args.experiment_id / "events.jsonl"
    if not events_path.exists():
        print(f"[错误] 找不到事件文件：{events_path}")
        return 1
    envelopes = load_recording(events_path)
    truth = GroundTruthInfo(
        labeled=args.ground_truth_labeled,
        source=args.ground_truth_source or "",
        note=args.note or "",
    )
    lookup = None
    if args.truth_file:
        data = json.loads(Path(args.truth_file).read_text(encoding="utf-8"))
        lookup = {str(k): float(v) for k, v in data.items()}
    evaluation = evaluate_doa(envelopes, truth, true_azimuth_lookup=lookup)
    report = format_evaluation_report(evaluation)
    print(report)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
        write_evaluation_csv(evaluation, out.with_suffix(".csv"))
        print(f"[评测] 报告已写入：{out}")
    return 0 if evaluation.is_precision_conclusion or not evaluation.labeled else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="实验记录与回放（P6/G5）")
    parser.add_argument("--root", default="experiments", help="实验根目录")
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("record", help="录制一次实验")
    rec.add_argument("--experiment-id", default=None)
    rec.add_argument("--research-mode", action="store_true", help="开启科研模式")
    rec.add_argument("--authorized", action="store_true", help="已获得录制授权")
    rec.add_argument("--events", type=int, default=20, help="写入的演示事件数")
    rec.add_argument("--azimuth", type=float, default=0.0)
    rec.add_argument("--calibration", default=None)
    rec.add_argument("--note", default=None)
    rec.add_argument("--ground-truth-labeled", action="store_true")
    rec.add_argument("--ground-truth-source", default=None)
    rec.set_defaults(func=cmd_record)

    ls = sub.add_parser("list", help="列出实验")
    ls.set_defaults(func=cmd_list)

    sh = sub.add_parser("show", help="显示实验 manifest")
    sh.add_argument("experiment_id")
    sh.set_defaults(func=cmd_show)

    rp = sub.add_parser("replay", help="同步回放实验")
    rp.add_argument("experiment_id")
    rp.add_argument("--seconds", type=float, default=5.0)
    rp.add_argument("--speed", type=float, default=1.0)
    rp.set_defaults(func=cmd_replay)

    ev = sub.add_parser("evaluate", help="DOA 评测")
    ev.add_argument("experiment_id")
    ev.add_argument("--ground-truth-labeled", action="store_true")
    ev.add_argument("--ground-truth-source", default=None)
    ev.add_argument("--truth-file", default=None, help="event_id -> 方位 的 JSON 映射")
    ev.add_argument("--note", default=None)
    ev.add_argument("--output", default=None, help="报告输出路径")
    ev.set_defaults(func=cmd_evaluate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
