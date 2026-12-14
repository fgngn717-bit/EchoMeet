import logging
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtWidgets import QApplication
from echomeet.app.bootstrap import AppContext
from echomeet.core.settings import Settings
from echomeet.core.status import SourceMode
from echomeet.sources.bus import EventBus
from echomeet.ui.console.main_window import ConsoleWindow

@pytest.fixture
def console(tmp_path):
    app = QApplication.instance() or QApplication([])
    ctx = AppContext(Settings(project_root=tmp_path),logging.getLogger('console-test'),SourceMode.SIMULATED)
    ctx.attach_bus(EventBus(ctx.sessions))
    win = ConsoleWindow(ctx)
    win._accounts.initialize_admin('owner','test password 123')
    win._accounts.login('owner','test password 123')
    yield win
    win.close(); app.processEvents()

def test_live_session_can_be_shared_and_only_ends_after_last_sensor(console):
    ctx=console._context
    session=console._ensure_live_session()
    assert console._ensure_live_session() is session
    console._audio_source=object()
    console._finish_live_if_idle()
    assert ctx.sessions.active is session
    console._audio_source=None
    console._finish_live_if_idle()
    assert ctx.sessions.active is None

def test_submitted_parameters_and_compensation_take_effect_on_restart(console):
    ctx=console._context; ctx.start_session(SourceMode.SIMULATED)
    console._on_restart_params_applied({'frame_length':2048})
    console._toggle_doa_source()
    assert ctx.doa_source.estimator._frame_samples==2048
    console._stop_doa_source()
    console._on_compensation_toggled(False)
    console._toggle_doa_source()
    assert ctx.doa_source.compensator is None

def test_loaded_replay_is_bound_and_starts_timer(console):
    from echomeet.core.events import EventEnvelope,EventType,DoaPayload
    from echomeet.core.timebase import now_monotonic_ns,now_utc
    ctx=console._context; session=ctx.start_session(SourceMode.SIMULATED)
    svc=console._experiment_service
    svc.start_experiment(experiment_id='replay-ui')
    ctx.bus.publish(EventEnvelope(event_id='e',session_id=session.session_id,sequence=0,
        event_type=EventType.DOA_ESTIMATE,source_mode=SourceMode.SIMULATED,source_id='sim:test',
        monotonic_ns=now_monotonic_ns(),utc=now_utc(),payload=DoaPayload(20.,True,'test',.5)))
    svc.stop_experiment();ctx.end_session()
    panel=console._experiment_panel;panel.refresh_experiments();panel._table.selectRow(0)
    panel._on_open_replay()
    assert ctx.sessions.active.mode is SourceMode.REPLAY
    assert console._replay_timer.isActive()
    console._on_replay_timer()
    assert panel._scheduler.status.published==1

def test_pcm_simulation_computes_directions_and_renders_waveform(console):
    from echomeet.core.events import EventType
    from echomeet.core.timebase import now_monotonic_ns
    import time
    ctx=console._context;events=[];ctx.bus.subscribe(events.append)
    console._start_pcm_simulation()
    console._on_pcm_timer()
    deadline=time.monotonic()+2
    while time.monotonic()<deadline and not any(e.event_type is EventType.DOA_ESTIMATE for e in events):
        QApplication.processEvents();time.sleep(.01)
    assert any(e.event_type is EventType.AUDIO_FRAME for e in events)
    assert any(e.event_type is EventType.DOA_ESTIMATE and e.payload.valid for e in events)
    assert console._waveform.has_data()
    assert ctx.source_mode is SourceMode.SIMULATED

def test_account_panel_initializes_logs_in_and_creates_member(console):
    panel=console._privacy_panel
    console._accounts.logout()
    panel._username_edit.setText('owner');panel._password_edit.setText('test password 123')
    panel._on_login()
    assert 'owner' in panel.account_text
    assert panel._password_edit.text()==''
    panel._username_edit.setText('member');panel._password_edit.setText('member password 123')
    panel._on_create_member()
    assert console._accounts.store.verify('member','member password 123') is not None
    panel._on_logout()
    assert console._accounts.current_user() is None

def test_recording_saves_effective_configuration(console):
    ctx=console._context
    ctx.apply_algorithm_parameters({'frame_length':2048})
    console._start_pcm_simulation()
    panel=console._experiment_panel
    panel._auth_research.setChecked(True);panel._auth_record.setChecked(True)
    panel._on_start();console._on_pcm_timer();panel._on_stop()
    entry=console._experiment_service.list_experiments()[0]
    manifest=console._experiment_service.load_manifest(entry.experiment_id)
    assert manifest.parameters['frame_length']==2048
    assert manifest.parameters['raw_channels']==[3,4,5,6]
    assert manifest.calibrations['doa'].startswith('sim-')

def test_audio_disconnect_is_visible_and_source_is_released(console):
    import numpy as np
    ctx=console._context;session=console._ensure_live_session()
    audio=ctx.create_audio_source();audio.bind(session)
    console._audio_source=audio
    audio._error='Device unavailable: unplugged';audio._stop_event.set()
    console._audio_visualizer._stats.blocks_received=1
    console._on_audio_timer()
    assert console._audio_source is None
    assert 'unplugged' in console._audio_status_label.text()
