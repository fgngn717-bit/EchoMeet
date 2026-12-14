import numpy as np
from dataclasses import replace
from test_software_pipeline import context
from echomeet.core.events import CameraPayload,EventEnvelope,EventType,CoordinateFrame
from echomeet.core.status import SourceMode
from echomeet.core.timebase import now_monotonic_ns,now_utc
from echomeet.experiments.service import ExperimentService

def test_camera_frames_require_separate_opt_in_and_roundtrip(tmp_path):
    ctx=context(tmp_path);session=ctx.start_session(SourceMode.LIVE)
    svc=ExperimentService(tmp_path/'experiments',ctx.sessions,ctx.bus,buffers=ctx.buffers)
    frame=np.arange(24*32*3,dtype=np.uint8).reshape(24,32,3)
    def camera(seq):
        return EventEnvelope(event_id=f'camera-{seq}',session_id=session.session_id,sequence=seq,
            event_type=EventType.CAMERA_FRAME_REF,source_mode=SourceMode.LIVE,source_id='camera:test',
            monotonic_ns=now_monotonic_ns(),utc=now_utc(),coordinate_frame=CoordinateFrame.CAMERA,
            payload=CameraPayload(ctx.buffers.put(frame),seq,32,24))
    svc.start_experiment(experiment_id='no-video',research_mode=True,recording_authorized=True)
    ctx.bus.publish(camera(0));m=svc.stop_experiment()
    assert not any(f.kind=='camera_frame' for f in m.files)
    svc.start_experiment(experiment_id='with-video',research_mode=True,recording_authorized=True,record_video=True)
    ctx.bus.publish(camera(1));m=svc.stop_experiment()
    assert any(f.kind=='camera_frame' for f in m.files)
    assert not svc.verify('with-video')
    ctx.end_session();r=ctx.start_session(SourceMode.REPLAY)
    scheduler=svc.open_replay('with-video');scheduler.bind(r);scheduler.start()
    received=[];ctx.bus.subscribe(received.append)
    scheduler.tick(ctx.bus,wall_ns=now_monotonic_ns()+1_000_000)
    assert np.array_equal(ctx.buffers.get(received[-1].payload.buffer_id),frame)
