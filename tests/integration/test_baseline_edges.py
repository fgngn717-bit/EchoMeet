import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
from dataclasses import replace
import numpy as np
import pytest
from test_software_pipeline import context,pose
from echomeet.core.events import EventEnvelope,EventType,DoaPayload,CoordinateFrame
from echomeet.core.status import SourceMode
from echomeet.core.timebase import now_monotonic_ns,now_utc

def test_hud_refresh_rate_and_unknown_clear_old_direction(tmp_path):
    from PySide6.QtWidgets import QApplication
    from echomeet.ui.hud.hud_window import HudWindow
    app=QApplication.instance() or QApplication([])
    ctx=context(tmp_path);session=ctx.start_session(SourceMode.SIMULATED)
    hud=HudWindow(ctx)
    try:
        hud.set_refresh_rate(15)
        assert 60<=hud._refresh_timer.interval()<=70
        ev=EventEnvelope(event_id='d',session_id=session.session_id,sequence=0,event_type=EventType.DOA_ESTIMATE,
            source_mode=SourceMode.SIMULATED,source_id='sim:test',monotonic_ns=now_monotonic_ns(),utc=now_utc(),
            payload=DoaPayload(20.,True,'test',.8))
        hud._on_event(ev);assert hud._radar._visible_points()
        hud._on_event(replace(ev,payload=DoaPayload(0.,False,'test',.1)))
        assert hud._radar._visible_points()==[]
    finally: hud.close()

def test_cli_demo_is_never_tagged_as_live(tmp_path):
    from echomeet.tools.experiment_cli import main
    from echomeet.experiments.manifest import ExperimentManifest
    assert main(['--root',str(tmp_path),'record','--experiment-id','demo','--events','2'])==0
    assert ExperimentManifest.load(tmp_path/'demo'/'manifest.json').source_mode=='simulated'

def test_audio_open_failure_is_reported_before_start_returns(tmp_path,monkeypatch):
    from echomeet.core.settings import AudioSettings
    from echomeet.sources.audio_live import AudioLiveSource
    from echomeet.core.errors import DeviceError
    import sounddevice
    ctx=context(tmp_path);session=ctx.start_session(SourceMode.LIVE)
    audio=AudioLiveSource(AudioSettings());audio.bind(session)
    monkeypatch.setattr(audio,'open',lambda:None)
    def fail(**kwargs): raise RuntimeError('device busy')
    monkeypatch.setattr(sounddevice,'RawInputStream',fail)
    try:
        with pytest.raises(DeviceError,match='device busy'):
            audio.start(ctx.bus)
    finally:audio.stop()

def test_recorder_refuses_overwrite(tmp_path):
    from echomeet.experiments.recorder import ExperimentRecorder
    a=ExperimentRecorder(tmp_path,'s','simulated',experiment_id='same');a.start();a.finalize()
    with pytest.raises(FileExistsError):
        ExperimentRecorder(tmp_path,'s','simulated',experiment_id='same').start()

def test_long_recording_keeps_pcm_memory_bounded(tmp_path):
    import tracemalloc,wave
    from echomeet.experiments.recorder import ExperimentRecorder
    rec=ExperimentRecorder(tmp_path,'s','simulated',research_mode=True,recording_authorized=True)
    rec.start()
    tracemalloc.start()
    try:
        for _ in range(80): rec.add_audio_block(np.zeros((10000,6),dtype=np.int16))
        current,_=tracemalloc.get_traced_memory()
        assert current<4_000_000
    finally:
        tracemalloc.stop();rec.finalize()
    with wave.open(str(rec.directory/'audio.wav')) as f: assert f.getnframes()==800000

def test_pose_history_uses_pose_at_audio_time_instead_of_newer_pose():
    from echomeet.algorithms.motion.rotating_compensator import RotatingHeadMotionCompensator
    comp=RotatingHeadMotionCompensator()
    comp.update_pose(0.,0.,10.,100_000_000)
    comp.update_pose(0.,0.,40.,150_000_000)
    result=comp.compensate(0.,120_000_000)
    assert result.compensated
    assert result.azimuth_head_deg==pytest.approx(10.)

def test_audio_timestamp_is_preserved_across_ui_queue(tmp_path):
    ctx=context(tmp_path);session=ctx.start_session(SourceMode.LIVE)
    audio=ctx.create_audio_source();audio.bind(session)
    captured=now_monotonic_ns()-50_000_000
    audio._queue.put((np.zeros((1024,6),dtype=np.int16),captured))
    received=[];ctx.bus.subscribe(received.append)
    audio.publish_pending(ctx.bus)
    assert received[0].monotonic_ns==captured

def test_finished_replay_can_seek_and_resume(tmp_path):
    from echomeet.sources.replay import write_recording
    from echomeet.sources.replay_scheduler import ReplayScheduler,PlaybackState
    from dataclasses import replace
    ctx=context(tmp_path);session=ctx.start_session(SourceMode.REPLAY)
    e=EventEnvelope(event_id='e',session_id='old',sequence=0,event_type=EventType.DOA_ESTIMATE,
        source_mode=SourceMode.SIMULATED,source_id='sim:test',monotonic_ns=100,utc=now_utc(),payload=DoaPayload(20.,True,'test',.5))
    write_recording(tmp_path/'events.jsonl',[e,replace(e,event_id='e2',sequence=1,monotonic_ns=200)])
    scheduler=ReplayScheduler(tmp_path/'events.jsonl');scheduler.bind(session);scheduler.start()
    scheduler.tick(ctx.bus,wall_ns=now_monotonic_ns()+1_000_000)
    assert scheduler.status.state is PlaybackState.FINISHED
    scheduler.seek(0);scheduler.resume()
    assert scheduler.status.state is PlaybackState.PLAYING

def test_restarting_estimator_in_same_session_keeps_publishing(tmp_path):
    from test_software_pipeline import wait_until
    from echomeet.algorithms.doa.synth import synth_multichannel
    ctx=context(tmp_path);session=ctx.start_session(SourceMode.LIVE)
    audio=ctx.create_audio_source();audio.bind(session)
    for _ in range(2):
        doa=ctx.create_doa_source();doa.bind(session);doa.start(ctx.bus)
        try:
            raw=synth_multichannel(ctx.doa_geometry,10,16000,seconds=.1,seed=2)
            audio._queue.put(np.column_stack((np.zeros((len(raw),2),dtype=np.int16),raw)))
            audio.publish_pending(ctx.bus)
            wait_until(lambda:doa.stats.published>0)
        finally:doa.stop()
