"""P6 实验记录 / manifest / 评测 / 回放调度测试（G5）。

G5 验收项对应的测试：
- 同一实验反复重放可重现同样的事件序列 → :class:`TestReplayDeterminism`
- 原始文件 SHA-256 不变 → :class:`TestManifestIntegrity`
- 无录制授权或不开启科研模式不持久化音视频 → :class:`TestAuthorizationGate`
- 报告自动引用测量或明确写明"未验证" → :class:`TestEvaluationHonesty`
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from echomeet.core.angles import wrap180
from echomeet.core.events import DoaPayload, EventEnvelope, EventType
from echomeet.core.session import SessionManager
from echomeet.core.status import SourceMode
from echomeet.core.timebase import TimeDomain, now_monotonic_ns, now_utc
from echomeet.experiments.evaluation import (
    evaluate_doa,
    format_evaluation_report,
    write_evaluation_csv,
)
from echomeet.experiments.index_db import ExperimentIndex, IndexEntry
from echomeet.experiments.manifest import (
    ExperimentManifest,
    GroundTruthInfo,
    new_manifest,
    sha256_file,
)
from echomeet.experiments.recorder import ExperimentRecorder
from echomeet.sources.bus import EventBus
from echomeet.sources.replay_scheduler import PlaybackState, ReplayScheduler


def _doa_event(seq: int, azimuth: float, event_id: str = "e") -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id,
        session_id="s",
        sequence=seq,
        event_type=EventType.DOA_ESTIMATE,
        source_mode=SourceMode.SIMULATED,
        source_id="sim",
        monotonic_ns=1_000_000_000 * seq,
        time_domain=TimeDomain.HOST_MONOTONIC,
        utc=now_utc(),
        payload=DoaPayload(
            azimuth_deg=azimuth, valid=True, algorithm="gcc-phat", reliability=0.9
        ),
    )


def _recorder(root: Path, **kwargs) -> ExperimentRecorder:
    recorder = ExperimentRecorder(
        root,
        session_id="session-1",
        source_mode=SourceMode.LIVE.value,
        **kwargs,
    )
    recorder.start()
    return recorder


class TestAuthorizationGate:
    """无授权 / 未开科研模式 → 不持久化音视频。"""

    def test_no_audio_file_without_authorization(self, tmp_path):
        recorder = _recorder(
            tmp_path,
            research_mode=True,
            recording_authorized=False,
            sample_rate_hz=16000,
        )
        recorder.add_audio_block(np.zeros((160, 4), dtype=np.int16))
        recorder.add_imu_sample(1, 0.0, 0.0, 0.0)
        manifest = recorder.finalize()
        assert not (recorder.directory / "audio.wav").exists()
        assert not (recorder.directory / "imu.csv").exists()
        assert manifest.entry_by_kind("audio") == []
        assert manifest.entry_by_kind("imu_csv") == []
        assert manifest.audio_video_persistence_allowed() is False

    def test_no_audio_file_without_research_mode(self, tmp_path):
        recorder = _recorder(
            tmp_path, research_mode=False, recording_authorized=True
        )
        recorder.add_audio_block(np.zeros((160, 4), dtype=np.int16))
        recorder.finalize()
        assert not (recorder.directory / "audio.wav").exists()

    def test_authorized_writes_audio_and_imu(self, tmp_path):
        recorder = _recorder(
            tmp_path,
            research_mode=True,
            recording_authorized=True,
            sample_rate_hz=16000,
        )
        assert recorder.add_audio_block(np.zeros((160, 4), dtype=np.int16)) is True
        assert recorder.add_imu_sample(1, 1.0, 2.0, 3.0) is True
        manifest = recorder.finalize()
        assert (recorder.directory / "audio.wav").exists()
        assert (recorder.directory / "imu.csv").exists()
        assert len(manifest.entry_by_kind("audio")) == 1
        assert manifest.audio_video_persistence_allowed() is True

    def test_events_always_recorded(self, tmp_path):
        """事件流是元数据/算法日志，无授权也记录（不含原始人声）。"""
        recorder = _recorder(tmp_path)
        recorder.record_event(_doa_event(0, 10.0))
        recorder.finalize()
        assert (recorder.directory / "events.jsonl").exists()

    def test_state_reports_no_persistence(self, tmp_path):
        recorder = _recorder(tmp_path)
        text = recorder.state.describe()
        assert "不持久化" in text
        assert "未开启科研模式" in text
        assert "未获得录制授权" in text

    def test_finalize_twice_rejected(self, tmp_path):
        recorder = _recorder(tmp_path)
        recorder.finalize()
        with pytest.raises(Exception):
            recorder.finalize()


class TestManifestIntegrity:
    """原始文件 SHA-256 不变。"""

    def test_manifest_round_trip(self, tmp_path):
        manifest = new_manifest("exp-1", "s-1", SourceMode.LIVE.value)
        manifest.ground_truth = GroundTruthInfo(labeled=True, source="manual")
        path = manifest.save(tmp_path / "manifest.json")
        loaded = ExperimentManifest.load(path)
        assert loaded.experiment_id == "exp-1"
        assert loaded.ground_truth.labeled is True
        assert loaded.ground_truth.source == "manual"

    def test_recorder_manifest_has_hashes(self, tmp_path):
        recorder = _recorder(
            tmp_path, research_mode=True, recording_authorized=True
        )
        recorder.record_event(_doa_event(0, 1.0))
        recorder.add_audio_block(np.zeros((320, 4), dtype=np.int16))
        manifest = recorder.finalize()
        assert manifest.files, "manifest 必须登记文件"
        for entry in manifest.files:
            assert len(entry.sha256) == 64
            assert entry.bytes > 0
        assert manifest.verify_files(recorder.directory) == []

    def test_tampering_is_detected(self, tmp_path):
        recorder = _recorder(
            tmp_path, research_mode=True, recording_authorized=True
        )
        recorder.add_audio_block(np.zeros((320, 4), dtype=np.int16))
        manifest = recorder.finalize()
        audio = recorder.directory / "audio.wav"
        data = bytearray(audio.read_bytes())
        data[100] ^= 0xFF
        audio.write_bytes(bytes(data))
        problems = manifest.verify_files(recorder.directory)
        assert problems, "篡改必须被检出"
        assert "哈希不符" in problems[0]

    def test_missing_file_is_detected(self, tmp_path):
        recorder = _recorder(tmp_path)
        recorder.record_event(_doa_event(0, 1.0))
        manifest = recorder.finalize()
        (recorder.directory / "events.jsonl").unlink()
        problems = manifest.verify_files(recorder.directory)
        assert problems and "缺失" in problems[0]

    def test_sha256_stable(self, tmp_path):
        target = tmp_path / "a.bin"
        target.write_bytes(b"echomeet")
        assert sha256_file(target) == sha256_file(target)

    def test_manifest_version_mismatch_rejected(self, tmp_path):
        path = tmp_path / "manifest.json"
        path.write_text(
            json.dumps(
                {
                    "manifest_version": "999",
                    "experiment_id": "x",
                    "session_id": "y",
                    "created_utc": "z",
                    "software_version": "0",
                    "event_schema_version": "1.0",
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(Exception):
            ExperimentManifest.load(path)

    def test_manifest_records_calibration_and_params(self, tmp_path):
        recorder = _recorder(
            tmp_path,
            calibrations={"doa": "sim-calib-linear"},
            parameters={"n_fft": 512},
            device_firmware={"imu": "WT901C"},
        )
        manifest = recorder.finalize()
        assert manifest.calibrations["doa"] == "sim-calib-linear"
        assert manifest.parameters["n_fft"] == 512
        assert manifest.device_firmware["imu"] == "WT901C"


class TestEvaluationHonesty:
    """报告自动引用测量，或明确写明未验证。"""

    def test_unlabeled_produces_no_statistics(self):
        evaluation = evaluate_doa(
            [_doa_event(i, float(i)) for i in range(5)],
            GroundTruthInfo(labeled=False),
        )
        assert evaluation.labeled is False
        assert evaluation.mean_abs_error_deg is None
        assert evaluation.median_abs_error_deg is None
        assert evaluation.max_abs_error_deg is None
        assert evaluation.is_precision_conclusion is False

    def test_unlabeled_report_says_not_precision(self):
        evaluation = evaluate_doa(
            [_doa_event(i, float(i)) for i in range(3)],
            GroundTruthInfo(labeled=False),
        )
        report = format_evaluation_report(evaluation)
        assert "不作为精度结论" in report
        assert "未标注" in report
        assert "平均绝对误差" not in report

    def test_unlabeled_csv_marks_itself(self, tmp_path):
        evaluation = evaluate_doa(
            [_doa_event(i, 1.0) for i in range(3)], GroundTruthInfo(labeled=False)
        )
        path = write_evaluation_csv(evaluation, tmp_path / "eval.csv")
        text = path.read_text(encoding="utf-8")
        assert "未标注真值" in text

    def test_labeled_statistics_are_computed(self):
        events = [
            _doa_event(0, 10.0, "a"),
            _doa_event(1, 12.0, "a"),
            _doa_event(2, 30.0, "b"),
        ]
        truth = {"a": 10.0, "b": 30.0}
        evaluation = evaluate_doa(
            events,
            GroundTruthInfo(labeled=True, source="fixed_source_manual"),
            true_azimuth_lookup=truth,
        )
        assert evaluation.labeled is True
        assert evaluation.mean_abs_error_deg is not None
        assert evaluation.mean_abs_error_deg == pytest.approx(2.0 / 3.0)
        assert evaluation.is_precision_conclusion is True
        assert len(evaluation.rows) == 2

    def test_labeled_report_cites_measurement(self):
        events = [_doa_event(0, 10.0, "a"), _doa_event(1, 30.0, "b")]
        evaluation = evaluate_doa(
            events,
            GroundTruthInfo(labeled=True, source="fixed_source_manual"),
            true_azimuth_lookup={"a": 10.0, "b": 30.0},
        )
        report = format_evaluation_report(evaluation)
        assert "平均绝对误差" in report
        assert "fixed_source_manual" in report

    def test_labeled_but_unpaired_is_reported(self):
        evaluation = evaluate_doa(
            [_doa_event(0, 10.0, "x")],
            GroundTruthInfo(labeled=True, source="manual"),
            true_azimuth_lookup={},
        )
        assert evaluation.mean_abs_error_deg is None
        assert "未能配对" in evaluation.note

    def test_circular_difference_used(self):
        """179° 与 −179° 的误差是 2°，不是 358°。"""
        events = [_doa_event(0, 179.0, "a")]
        evaluation = evaluate_doa(
            events,
            GroundTruthInfo(labeled=True, source="manual"),
            true_azimuth_lookup={"a": -179.0},
        )
        assert evaluation.mean_abs_error_deg == pytest.approx(2.0)

    def test_invalid_doa_events_excluded(self):
        envelope = EventEnvelope(
            event_id="bad",
            session_id="s",
            sequence=0,
            event_type=EventType.DOA_ESTIMATE,
            source_mode=SourceMode.SIMULATED,
            source_id="sim",
            monotonic_ns=1,
            time_domain=TimeDomain.HOST_MONOTONIC,
            utc=now_utc(),
            payload=DoaPayload(azimuth_deg=0.0, valid=False, algorithm="gcc-phat"),
        )
        evaluation = evaluate_doa([envelope], GroundTruthInfo(labeled=True))
        assert evaluation.total_estimates == 0

    def test_algorithm_filter(self):
        events = [_doa_event(0, 10.0), _doa_event(1, 20.0)]
        evaluation = evaluate_doa(
            events, GroundTruthInfo(labeled=False), algorithm_filter="other"
        )
        assert evaluation.total_estimates == 0


class TestIndexDb:
    def test_add_and_list(self, tmp_path):
        index = ExperimentIndex(tmp_path / "index.db")
        index.add(
            IndexEntry(
                experiment_id="exp-1",
                session_id="s-1",
                created_utc="2026-01-01T00:00:00+00:00",
                path=str(tmp_path / "exp-1"),
                event_count=10,
                duration_ms=1234,
                source_mode="live",
                research_mode=True,
                recording_authorized=True,
                audio_persisted=True,
                ground_truth_labeled=False,
                manifest_sha256="a" * 64,
                software_version="0.1.0",
            )
        )
        assert index.count() == 1
        entry = index.get("exp-1")
        assert entry is not None and entry.event_count == 10
        assert entry.audio_persisted is True

    def test_add_is_idempotent(self, tmp_path):
        index = ExperimentIndex(tmp_path / "index.db")
        entry = IndexEntry(
            experiment_id="e",
            session_id="s",
            created_utc="t",
            path="p",
            event_count=1,
            duration_ms=0,
            source_mode="sim",
            research_mode=False,
            recording_authorized=False,
            audio_persisted=False,
            ground_truth_labeled=False,
            manifest_sha256="",
            software_version="0",
        )
        index.add(entry)
        index.add(entry)
        assert index.count() == 1

    def test_filter_by_session_and_ground_truth(self, tmp_path):
        index = ExperimentIndex(tmp_path / "index.db")
        base = dict(
            session_id="s1",
            created_utc="t",
            path="p",
            event_count=0,
            duration_ms=0,
            source_mode="sim",
            research_mode=False,
            recording_authorized=False,
            audio_persisted=False,
            ground_truth_labeled=False,
            manifest_sha256="",
            software_version="0",
        )
        index.add(IndexEntry(experiment_id="a", **base))
        index.add(IndexEntry(experiment_id="b", **{**base, "ground_truth_labeled": True}))
        assert len(index.list(session_id="s1")) == 2
        assert [e.experiment_id for e in index.list(only_ground_truth=True)] == ["b"]
        assert index.list(session_id="other") == []

    def test_remove(self, tmp_path):
        index = ExperimentIndex(tmp_path / "index.db")
        index.add(
            IndexEntry(
                experiment_id="x",
                session_id="s",
                created_utc="t",
                path="p",
                event_count=0,
                duration_ms=0,
                source_mode="sim",
                research_mode=False,
                recording_authorized=False,
                audio_persisted=False,
                ground_truth_labeled=False,
                manifest_sha256="",
                software_version="0",
            )
        )
        assert index.remove("x") is True
        assert index.remove("x") is False

    def test_export_json(self, tmp_path):
        index = ExperimentIndex(tmp_path / "index.db")
        path = index.export_json(tmp_path / "out.json")
        assert json.loads(path.read_text(encoding="utf-8")) == []


class TestReplayDeterminism:
    """同一实验反复重放可重现同样的事件序列。"""

    def _make_recording(self, tmp_path: Path) -> Path:
        recorder = _recorder(tmp_path)
        for i in range(5):
            recorder.record_event(_doa_event(i, float(i * 10), f"e{i}"))
        recorder.finalize()
        return recorder.directory / "events.jsonl"

    def _run_once(self, path: Path, session_id: str) -> list[tuple]:
        manager = SessionManager()
        session = manager.start_session(mode=SourceMode.REPLAY)
        scheduler = ReplayScheduler(path)
        scheduler.bind(session)
        scheduler.start()
        bus = EventBus(manager)
        published: list[tuple] = []
        bus.subscribe(lambda env: published.append((env.event_id, env.sequence)))
        wall = 1_000_000_000
        for _ in range(200):
            scheduler.tick(bus, wall_ns=wall)
            wall += 50_000_000  # 每次推进 50 ms
        return published

    def test_two_replays_produce_same_sequence(self, tmp_path):
        path = self._make_recording(tmp_path)
        first = self._run_once(path, "s1")
        second = self._run_once(path, "s2")
        assert first == second, "反复重放必须得到同样的事件序列"
        assert len(first) == 5

    def test_replay_event_ids_preserved(self, tmp_path):
        path = self._make_recording(tmp_path)
        published = self._run_once(path, "s1")
        assert [e for e, _ in published] == ["e0", "e1", "e2", "e3", "e4"]

    def test_sequences_strictly_increasing(self, tmp_path):
        path = self._make_recording(tmp_path)
        published = self._run_once(path, "s1")
        seqs = [s for _, s in published]
        assert seqs == sorted(seqs)
        assert len(set(seqs)) == len(seqs)


class TestReplayControls:
    def _setup(self, tmp_path: Path):
        recorder = _recorder(tmp_path)
        for i in range(10):
            recorder.record_event(_doa_event(i, float(i), f"e{i}"))
        recorder.finalize()
        manager = SessionManager()
        session = manager.start_session(mode=SourceMode.REPLAY)
        scheduler = ReplayScheduler(recorder.directory / "events.jsonl")
        scheduler.bind(session)
        scheduler.start()
        return scheduler, EventBus(manager)

    def test_pause_stops_publishing(self, tmp_path):
        scheduler, bus = self._setup(tmp_path)
        scheduler.tick(bus, wall_ns=1_000_000_000)
        published = len(scheduler.status.__dict__) and scheduler.status.published
        scheduler.pause()
        assert scheduler.status.state is PlaybackState.PAUSED
        before = scheduler.status.published
        for _ in range(10):
            scheduler.tick(bus, wall_ns=2_000_000_000)
        assert scheduler.status.published == before

    def test_resume_continues(self, tmp_path):
        scheduler, bus = self._setup(tmp_path)
        scheduler.tick(bus, wall_ns=1_000_000_000)
        scheduler.pause()
        scheduler.resume()
        assert scheduler.status.state is PlaybackState.PLAYING
        scheduler.tick(bus, wall_ns=2_000_000_000)
        assert scheduler.status.published > 0

    def test_speed_is_clamped(self, tmp_path):
        scheduler, _ = self._setup(tmp_path)
        assert scheduler.set_speed(100.0) == 4.0
        assert scheduler.set_speed(0.01) == 0.25
        assert scheduler.set_speed(2.0) == 2.0

    def test_invalid_speed_rejected(self, tmp_path):
        scheduler, _ = self._setup(tmp_path)
        with pytest.raises(Exception):
            scheduler.set_speed(0)
        with pytest.raises(Exception):
            scheduler.set_speed(-1)

    def test_seek_fires_clear_callback(self, tmp_path):
        """跳转必须清空过期 HUD 状态 → 必须触发回调。"""
        cleared: list = []
        recorder = _recorder(tmp_path)
        for i in range(10):
            recorder.record_event(_doa_event(i, float(i), f"e{i}"))
        recorder.finalize()
        manager = SessionManager()
        session = manager.start_session(mode=SourceMode.REPLAY)
        scheduler = ReplayScheduler(
            recorder.directory / "events.jsonl", on_seek=cleared.append
        )
        scheduler.bind(session)
        scheduler.start()
        result = scheduler.seek(5_000_000_000)
        assert result.cleared is True
        assert len(cleared) == 1
        assert cleared[0].actual_ns == 5_000_000_000

    def test_seek_repositions_cursor(self, tmp_path):
        scheduler, bus = self._setup(tmp_path)
        scheduler.tick(bus, wall_ns=6_000_000_000)
        published_before = scheduler.status.published
        assert published_before > 0
        scheduler.seek(0)
        assert scheduler.status.published == published_before  # 计数不重置但游标归零
        scheduler.tick(bus, wall_ns=7_000_000_000)
        assert scheduler.status.published > published_before

    def test_seek_ratio(self, tmp_path):
        scheduler, _ = self._setup(tmp_path)
        result = scheduler.seek_ratio(0.5)
        assert 0 < result.actual_ns <= scheduler.status.duration_ns

    def test_finished_state(self, tmp_path):
        scheduler, bus = self._setup(tmp_path)
        # 墙钟必须**递增**才能推进时间轴；同一时刻重复 tick 不推进（正确行为）
        wall = 1_000_000_000
        for _ in range(300):
            scheduler.tick(bus, wall_ns=wall)
            wall += 100_000_000  # 每次推进 100 ms
        assert scheduler.status.state is PlaybackState.FINISHED
        assert scheduler.status.published == scheduler.event_count

    def test_same_wallclock_does_not_advance(self, tmp_path):
        """回归：同一墙钟重复 tick 不得让时间轴凭空前进。"""
        scheduler, bus = self._setup(tmp_path)
        scheduler.tick(bus, wall_ns=1_000_000_000)
        position = scheduler.status.position_ns
        for _ in range(5):
            scheduler.tick(bus, wall_ns=1_000_000_000)
        assert scheduler.status.position_ns == position

    def test_status_describe(self, tmp_path):
        scheduler, _ = self._setup(tmp_path)
        text = scheduler.status.describe()
        assert "回放" in text
        assert "ms" in text
