"""Research baseline regressions exercise real composition without devices."""
import logging
import time
import wave

import numpy as np
import pytest

from echomeet.app.bootstrap import AppContext
from echomeet.core.events import CoordinateFrame, EventEnvelope, EventType, ImuPayload
from echomeet.core.settings import Settings
from echomeet.core.status import SourceMode
from echomeet.core.timebase import now_monotonic_ns, now_utc
from echomeet.sources.bus import EventBus
from echomeet.algorithms.doa.synth import synth_multichannel
from echomeet.experiments.service import ExperimentService


def context(root):
    ctx = AppContext(Settings(project_root=root), logging.getLogger('pipeline-test'), SourceMode.SIMULATED)
    ctx.attach_bus(EventBus(ctx.sessions))
    return ctx


def pose(ctx, yaw=30., sequence=0):
    return EventEnvelope(event_id=f'imu-{sequence}', session_id=ctx.sessions.active.session_id,
        sequence=sequence, event_type=EventType.IMU_POSE, source_mode=ctx.sessions.active.mode,
        source_id='test:imu', monotonic_ns=now_monotonic_ns(), utc=now_utc(),
        coordinate_frame=CoordinateFrame.HEAD,
        payload=ImuPayload(roll_deg=0., pitch_deg=0., yaw_deg=yaw))


def wait_until(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.01)
    assert predicate()


def test_live_audio_and_imu_reach_real_estimator(tmp_path):
    ctx = context(tmp_path)
    session = ctx.start_session(SourceMode.LIVE)
    audio = ctx.create_audio_source(); audio.bind(session)
    doa = ctx.create_doa_source(); doa.bind(session)
    received = []; ctx.bus.subscribe(received.append)
    doa.start(ctx.bus)
    try:
        ctx.bus.publish(pose(ctx))
        raw = synth_multichannel(ctx.doa_geometry, -20, 16000, seconds=.1, seed=4)
        # Two processed channels plus four independent raw channels.
        six = np.column_stack((np.zeros((len(raw), 2), dtype=np.int16), raw))
        audio._queue.put(six); audio.publish_pending(ctx.bus)
        wait_until(lambda: any(e.event_type is EventType.DOA_ESTIMATE for e in received))
        result = next(e for e in received if e.event_type is EventType.DOA_ESTIMATE)
        assert result.payload.valid
        assert result.coordinate_frame is CoordinateFrame.WORLD_RELATIVE
        assert abs(result.payload.azimuth_deg - 10) < 4
        assert doa.last_compensation.compensated
        assert result.payload.azimuth_array_deg == pytest.approx(-20,abs=4)
        assert result.payload.compensated is True
        assert result.payload.imu_age_ns is not None
    finally:
        doa.stop()


def test_service_records_pcm_and_pose_from_bus_and_rehydrates_replay(tmp_path):
    ctx = context(tmp_path); session = ctx.start_session(SourceMode.LIVE)
    audio = ctx.create_audio_source(); audio.bind(session)
    service = ExperimentService(tmp_path/'experiments', ctx.sessions, ctx.bus, buffers=ctx.buffers)
    service.start_experiment(experiment_id='roundtrip', research_mode=True, recording_authorized=True)
    data = np.arange(6144, dtype=np.int16).reshape(1024, 6)
    audio._queue.put(data); audio.publish_pending(ctx.bus); ctx.bus.publish(pose(ctx))
    manifest = service.stop_experiment()
    assert {'audio', 'imu_csv'}.issubset({f.kind for f in manifest.files})
    assert not service.verify('roundtrip')
    audio_file = next(f for f in manifest.files if f.kind == 'audio')
    with wave.open(str(service.root/'roundtrip'/audio_file.path)) as f:
        assert f.getframerate() == 16000
        assert np.array_equal(np.frombuffer(f.readframes(1024), '<i2').reshape(-1, 6), data)
    ctx.end_session(); replay_session = ctx.start_session(SourceMode.REPLAY)
    scheduler = service.open_replay('roundtrip'); scheduler.bind(replay_session); scheduler.start()
    events = []; ctx.bus.subscribe(events.append)
    scheduler.tick(ctx.bus, wall_ns=now_monotonic_ns()+10_000_000_000)
    event = next(e for e in events if e.event_type is EventType.AUDIO_FRAME)
    assert np.array_equal(ctx.buffers.get(event.payload.buffer_id), data)
    assert event.origin.mode is SourceMode.LIVE


def test_unconsented_recording_never_persists_pcm(tmp_path):
    ctx = context(tmp_path); session = ctx.start_session(SourceMode.LIVE)
    audio = ctx.create_audio_source(); audio.bind(session)
    service = ExperimentService(tmp_path/'experiments', ctx.sessions, ctx.bus, buffers=ctx.buffers)
    service.start_experiment(experiment_id='private')
    audio._queue.put(np.zeros((1024,6), np.int16)); audio.publish_pending(ctx.bus)
    manifest = service.stop_experiment()
    assert not any(f.kind == 'audio' for f in manifest.files)
    assert not list(service.root.rglob('*.wav'))


def test_algorithm_parameters_reach_new_instance(tmp_path):
    ctx = context(tmp_path)
    ctx.apply_algorithm_parameters({'frame_length':2048, 'mic_spacing_m':.08, 'max_pose_age_ms':50})
    source = ctx.create_doa_source()
    assert source.estimator._frame_samples == 2048
    assert ctx.doa_geometry.max_separation_m == pytest.approx(.24)
    assert source.compensator._max_pose_age_ns == 50_000_000


@pytest.mark.parametrize('name', ['../escape', 'a/b', 'a\\b', '..'])
def test_experiment_id_cannot_escape_root(tmp_path, name):
    from echomeet.experiments.recorder import ExperimentRecorder
    with pytest.raises((ValueError, OSError)):
        ExperimentRecorder(tmp_path, 's', 'simulated', experiment_id=name).start()
