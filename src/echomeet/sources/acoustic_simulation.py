"""无硬件 PCM 场景：生成音频和姿态，由正常 DOA 管线计算方向。"""
from __future__ import annotations

import numpy as np
from echomeet.algorithms.doa.synth import synth_multichannel
from echomeet.core.events import AudioPayload, ImuPayload, EventEnvelope, EventType, CoordinateFrame
from echomeet.core.status import SourceMode
from echomeet.core.timebase import now_monotonic_ns, now_utc
from echomeet.sources.base import DataSource


class AcousticSimulationSource(DataSource):
    mode = SourceMode.SIMULATED

    def __init__(self, geometry, buffers, sample_rate=16000, channels=6, raw_channels=(3,4,5,6)):
        super().__init__('sim:acoustic-pcm')
        self.geometry=geometry; self.buffers=buffers
        self.sample_rate=sample_rate; self.channels=channels; self.raw_channels=raw_channels
        self.running=False; self._sample_callback=None; self._index=0

    def set_sample_callback(self, callback):
        self._sample_callback=callback

    def start(self, bus):
        if self.session is None or self.session.mode is not SourceMode.SIMULATED:
            raise ValueError('PCM 模拟源必须绑定 simulated 会话')
        if len(self.raw_channels)!=self.geometry.mic_count or max(self.raw_channels)>self.channels:
            raise ValueError('模拟通道映射与阵列不匹配')
        self.running=True

    def stop(self):
        self.running=False

    def tick(self, bus):
        if not self.running:
            return
        yaw=30.*np.sin(self._index*.025)
        raw=synth_multichannel(self.geometry, 15.-yaw, self.sample_rate, seconds=.064, seed=100+self._index)
        data=np.zeros((len(raw),self.channels),dtype=np.int16)
        for col,channel in enumerate(self.raw_channels):
            data[:,channel-1]=raw[:,col]
        self._index+=1
        mono=now_monotonic_ns()
        def envelope(kind,payload,frame):
            seq=self.next_sequence()
            return EventEnvelope(event_id=f'{self.session.session_id}:pcm:{seq}',session_id=self.session.session_id,
                sequence=seq,event_type=kind,source_mode=self.mode,source_id=self.source_id,
                monotonic_ns=mono,utc=now_utc(),coordinate_frame=frame,
                expires_monotonic_ns=mono+500_000_000,payload=payload)
        bus.publish(envelope(EventType.IMU_POSE,ImuPayload(0.,0.,float(yaw)),CoordinateFrame.HEAD))
        bus.publish(envelope(EventType.AUDIO_FRAME,AudioPayload(self.buffers.put(data),self.channels,
            self.sample_rate,len(data),'sim:raw-map'),CoordinateFrame.ARRAY))
        if self._sample_callback:
            self._sample_callback(data)
