"""可复用 UI 组件（P5/P6/P7 页面层）。

- :mod:`~echomeet.ui.widgets.plots` —— 波形/频谱/DOA/IMU 实时绘图
- :mod:`~echomeet.ui.widgets.parameter_panel` —— 算法参数（区分即时/需重启）
- :mod:`~echomeet.ui.widgets.experiment_panel` —— 实验录制/回放/报告
- :mod:`~echomeet.ui.widgets.privacy_panel` —— 隐私与账户（P7 接口预留）
- :mod:`~echomeet.ui.widgets.calibration_panel` —— 标定（G1/G2 接口预留）
"""

from echomeet.ui.widgets.calibration_panel import CalibrationPanel
from echomeet.ui.widgets.experiment_panel import ExperimentPanel
from echomeet.ui.widgets.parameter_panel import (
    DEFAULT_PARAMS,
    ParameterPanel,
    ParamScope,
    ParamSpec,
)
from echomeet.ui.widgets.plots import (
    DoaPolarPlot,
    ImuPosePlot,
    SpectrumPlot,
    StatusLamp,
    WaveformPlot,
)
from echomeet.ui.widgets.privacy_panel import (
    AccountRole,
    AccountState,
    PermissionGate,
    PrivacyPanel,
    PrivacySettings,
)

__all__ = [
    "AccountRole",
    "AccountState",
    "CalibrationPanel",
    "DEFAULT_PARAMS",
    "DoaPolarPlot",
    "ExperimentPanel",
    "ImuPosePlot",
    "ParameterPanel",
    "ParamScope",
    "ParamSpec",
    "PermissionGate",
    "PrivacyPanel",
    "PrivacySettings",
    "SpectrumPlot",
    "StatusLamp",
    "WaveformPlot",
]
