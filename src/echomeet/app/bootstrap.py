"""应用上下文组装（组合根）。

P0：加载配置 -> 初始化日志 -> 只读探测设备 -> 固定模拟模式。
P1：挂接 SessionManager + EventBus；UI 与算法层只订阅总线，
不直接调用设备读写或数据源内部状态。
P2/P3：提供 AudioLiveSource / ImuLiveSource 的工厂入口；只有在用户显式
启动实时采集且设备实测可用时才发布 live 事件，无设备时保持模拟模式。
"""

from __future__ import annotations

import logging
import json
import math
from uuid import uuid4
from dataclasses import dataclass, field
from pathlib import Path

from echomeet import __version__
from echomeet.algorithms.doa.geometry import ArrayGeometry, linear_array, load_geometry
from echomeet.algorithms.motion.rotating_compensator import RotatingHeadMotionCompensator
from echomeet.core.logging_setup import setup_logging
from echomeet.core.protocol import EVENT_SCHEMA_VERSION
from echomeet.core.session import Session, SessionManager
from echomeet.core.settings import Settings
from echomeet.core.status import DeviceReport, SourceMode
from echomeet.devices.audio.probe import AudioProbe
from echomeet.devices.camera.probe import CameraProbe
from echomeet.devices.imu.probe import ImuProbe
from echomeet.sources.audio_live import AudioLiveSource
from echomeet.sources.buffers import BoundedBufferRegistry, BufferRegistry
from echomeet.sources.bus import EventBus
from echomeet.sources.doa_source import DoaEstimatorSource
from echomeet.sources.imu_live import ImuLiveSource


@dataclass
class AppContext:
    """双窗口共享的应用上下文。"""

    settings: Settings
    logger: logging.Logger
    source_mode: SourceMode
    sessions: SessionManager = field(default_factory=SessionManager)
    bus: EventBus | None = None
    device_reports: list[DeviceReport] = field(default_factory=list)
    audio_source: AudioLiveSource | None = None
    imu_source: ImuLiveSource | None = None
    buffers: BufferRegistry = field(default_factory=BoundedBufferRegistry)
    doa_source: DoaEstimatorSource | None = None
    compensator: RotatingHeadMotionCompensator | None = None
    doa_geometry: ArrayGeometry | None = None
    algorithm_parameters: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        # 默认几何固定为**合成假设**（sim-calib-linear）。它不是标定结果，
        # verified 恒为 False；G1 实测核对前不得据其宣称真实定位能力。
        # 这里就赋好值，标定面板在未启动 DOA 源时也能如实展示当前假设。
        if self.doa_geometry is None:
            self.doa_geometry = linear_array(0.04, 4)
        parameter_path = self.settings.project_root / "configs" / "local_algorithm.json"
        if parameter_path.exists():
            self.apply_algorithm_parameters(json.loads(parameter_path.read_text(encoding="utf-8")), persist=False)

    @property
    def software_version(self) -> str:
        return __version__

    @property
    def event_schema_version(self) -> str:
        return EVENT_SCHEMA_VERSION

    # ---- 会话与总线 ----

    def attach_bus(self, bus: EventBus) -> None:
        """挂接事件总线（由 main 在 UI 创建前调用）。"""
        self.bus = bus

    def start_session(self, mode: SourceMode, note: str = "") -> Session:
        """开启新会话并重置总线序号记录。已有活动会话时显式报错。"""
        assert self.bus is not None  # main 启动流程保证先挂总线
        session = self.sessions.start_session(mode, note=note)
        self.source_mode = mode
        self.bus.reset()
        self.logger.info("会话开始：%s（模式 %s）%s", session.session_id[:8], mode.value, note)
        return session

    def end_session(self) -> Session:
        """结束当前会话并重置总线序号记录。"""
        assert self.bus is not None
        ended = self.sessions.end_session()
        self.bus.reset()
        self.logger.info("会话结束：%s", ended.session_id[:8])
        return ended

    # ---- 设备探测 ----

    def refresh_devices(self) -> list[DeviceReport]:
        """重新执行只读探测并更新快照。"""
        self.device_reports = _probe_all(self.settings)
        for report in self.device_reports:
            self.logger.info(
                "设备探测 [%s] %s -> %s：%s",
                report.kind,
                report.device_id,
                report.display_status,
                report.detail,
            )
        return self.device_reports

    # ---- 实时采集源（P2/P3）----

    def create_audio_source(self) -> AudioLiveSource:
        """创建音频实时源（不打开设备；open/start 失败会显式报错）。"""
        self.audio_source = AudioLiveSource(self.settings.audio, buffers=self.buffers,
            source_id=f"live:xvf3800:{uuid4().hex}")
        return self.audio_source

    def create_imu_source(self) -> ImuLiveSource:
        """创建 IMU 实时源（不打开串口；open/start 失败会显式报错）。"""
        self.imu_source = ImuLiveSource(self.settings.imu, source_id=f"live:wt901c:{uuid4().hex}")
        return self.imu_source

    # ---- 方向估计源（P4/G3）----

    def apply_algorithm_parameters(self, parameters: dict, *, persist: bool = True) -> None:
        limits = {"frame_length": (128,4096), "overlap_ratio": (0,.9),
                  "mic_spacing_m": (.01,.2), "energy_threshold": (.0001,1),
                  "max_pose_age_ms": (20,2000), "confidence_threshold": (0,1)}
        for key, value in parameters.items():
            if key == "algorithm" and value == "gcc-phat":
                continue
            if key not in limits or type(value) not in (int,float) or not math.isfinite(value):
                raise ValueError(f"无效算法参数：{key}")
            if not limits[key][0] <= value <= limits[key][1]:
                raise ValueError(f"算法参数超出范围：{key}")
            if key in ("frame_length", "max_pose_age_ms") and int(value) != value:
                raise ValueError(f"算法参数必须为整数：{key}")
        self.algorithm_parameters.update(parameters)
        if persist:
            path = self.settings.project_root / "configs" / "local_algorithm.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.algorithm_parameters, indent=2), encoding="utf-8")

    def research_snapshot(self) -> dict:
        parameters=dict(self.algorithm_parameters)
        parameters.update(sample_rate_hz=self.settings.audio.sample_rate_hz,
            raw_channels=list(self.settings.audio.raw_channels),
            capture_channels=self.settings.audio.channels,
            geometry_verified=self.doa_geometry.verified)
        if self.doa_source is not None:
            estimator=self.doa_source.estimator
            parameters.update(frame_length=estimator._frame_samples,
                overlap_ratio=1-estimator._hop_ratio,
                vad_threshold_dbfs=estimator._vad_threshold_dbfs,
                min_pair_reliability=estimator._min_pair_reliability,
                compensation_enabled=self.doa_source.compensator is not None)
        return {"sample_rate_hz":self.settings.audio.sample_rate_hz,
            "calibrations":{"doa":self.doa_geometry.calibration_id},
            "parameters":parameters}

    def create_doa_source(
        self,
        geometry: ArrayGeometry | None = None,
        with_compensation: bool = True,
    ) -> DoaEstimatorSource:
        """创建 DOA 估计源。

        默认使用 **合成几何**（``sim-calib-linear``，4 麦 4 cm 线性阵）：
        真实阵列的通道顺序与阵元间距尚未实测核对（G1 未通过），
        因此不得把合成几何当作标定结果使用。
        """
        if geometry is None:
            if self.settings.audio.geometry_path:
                path = Path(self.settings.audio.geometry_path)
                geometry = load_geometry(path if path.is_absolute() else self.settings.project_root / path)
            else:
                geometry = linear_array(float(self.algorithm_parameters.get("mic_spacing_m", .04)), 4)
        self.doa_geometry = geometry
        self.compensator = RotatingHeadMotionCompensator(
            max_pose_age_ns=int(self.algorithm_parameters.get("max_pose_age_ms",200)*1_000_000)
        ) if with_compensation else None
        self.doa_source = DoaEstimatorSource(
            source_id=f"doa:gcc-phat:{uuid4().hex}",
            geometry=geometry,
            sample_rate_hz=self.settings.audio.sample_rate_hz,
            buffers=self.buffers,
            compensator=self.compensator,
            raw_channels=self.settings.audio.raw_channels,
            frame_samples=int(self.algorithm_parameters.get("frame_length",1024)),
            hop_ratio=1-float(self.algorithm_parameters.get("overlap_ratio",.5)),
            vad_dbfs=20*math.log10(float(self.algorithm_parameters.get("energy_threshold",.00316227766))),
            min_reliability=float(self.algorithm_parameters.get("confidence_threshold",.05)),
        )
        self.logger.info(
            "DOA 估计源已创建：几何 %s（verified=%s，未实测核对时不可用于精度声明）",
            geometry.calibration_id,
            geometry.verified,
        )
        return self.doa_source


def _probe_all(settings: Settings) -> list[DeviceReport]:
    probes = (
        AudioProbe(settings.audio),
        ImuProbe(settings.imu),
        CameraProbe(settings.camera),
    )
    return [probe.probe() for probe in probes]


def build_context(
    config_path: Path | str | None = None,
    project_root: Path | str | None = None,
) -> AppContext:
    """构建应用上下文。无硬件/无配置时安全降级为模拟模式。"""
    settings = Settings.load(config_path=config_path, project_root=project_root)
    logger = setup_logging(settings)
    logger.info(
        "EchoMeet v%s 启动（事件协议 %s，P2 音频能力工具 / P3 IMU 解析已接入）",
        __version__,
        EVENT_SCHEMA_VERSION,
    )
    # live 采集默认不启动；需在 UI/工具中显式开启并成功打开设备后才发布 live 事件。
    context = AppContext(settings=settings, logger=logger, source_mode=SourceMode.SIMULATED)
    context.refresh_devices()
    context.attach_bus(EventBus(context.sessions))
    logger.info(
        "数据源模式：%s（默认模拟；实时采集须显式启动且设备实测可用，"
        "硬件关卡 G1/G2 状态见 docs 验收记录）",
        context.source_mode.value,
    )
    return context
