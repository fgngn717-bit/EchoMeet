"""算法参数面板（P5 任务 5）。

**核心约束**：必须区分
- **即时生效**（如显示增益、HUD 刷新率）—— 改动立刻影响 UI 行为；
- **必须重新执行**（如 FFT 窗长、帧重叠率、阵列间距）—— 只写入配置，
  需停止并重启数据源才真正生效，面板上要**明确提示**，不能让用户以为
  已经生效。

实现方式：每个参数声明 ``scope``，提交时按 scope 分流：
``LIVE`` 直接回调应用；``RESTART_REQUIRED`` 只落到待应用区并亮起提示条。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from echomeet.ui.theme import COLORS


class ParamScope(str, Enum):
    """参数生效范围。"""

    LIVE = "live"  # 即时生效
    RESTART_REQUIRED = "restart"  # 必须重新执行数据源


@dataclass
class ParamSpec:
    """一个可调参数的定义。"""

    key: str
    label: str
    scope: ParamScope
    kind: str  # "int" | "float" | "choice"
    default: object
    minimum: float = 0.0
    maximum: float = 1.0
    step: float = 0.1
    decimals: int = 2
    choices: tuple[str, ...] = ()
    unit: str = ""
    tooltip: str = ""


#: DOA 与显示相关的可调参数（与 algorithms/doa 的配置项对齐）
DEFAULT_PARAMS: tuple[ParamSpec, ...] = (
    ParamSpec(
        key="display_gain",
        label="波形显示增益",
        scope=ParamScope.LIVE,
        kind="float",
        default=1.0,
        minimum=0.1,
        maximum=20.0,
        step=0.1,
        decimals=1,
        unit="×",
        tooltip="只影响波形显示幅度，不改变采集数据",
    ),
    ParamSpec(
        key="hud_fps",
        label="HUD 刷新率",
        scope=ParamScope.LIVE,
        kind="int",
        default=30,
        minimum=5,
        maximum=60,
        step=5,
        unit="fps",
        tooltip="UI 渲染限速；降低可减轻 CPU 占用，不影响采集",
    ),
    ParamSpec(
        key="frame_length",
        label="FFT 窗长",
        scope=ParamScope.RESTART_REQUIRED,
        kind="int",
        default=1024,
        minimum=128,
        maximum=4096,
        step=128,
        unit="点",
        tooltip="改变后必须停止并重新启动方向估计才会生效",
    ),
    ParamSpec(
        key="overlap_ratio",
        label="帧重叠率",
        scope=ParamScope.RESTART_REQUIRED,
        kind="float",
        default=0.5,
        minimum=0.0,
        maximum=0.9,
        step=0.05,
        decimals=2,
        tooltip="改变后必须重新启动方向估计才会生效",
    ),
    ParamSpec(
        key="mic_spacing_m",
        label="阵元间距",
        scope=ParamScope.RESTART_REQUIRED,
        kind="float",
        default=0.04,
        minimum=0.01,
        maximum=0.2,
        step=0.005,
        decimals=3,
        unit="m",
        tooltip="这是**合成几何假设**；真实间距需实测标定后才能固定",
    ),
    ParamSpec(
        key="energy_threshold",
        label="能量门限",
        scope=ParamScope.RESTART_REQUIRED,
        kind="float",
        default=0.01,
        minimum=0.0001,
        maximum=1.0,
        step=0.001,
        decimals=4,
        tooltip="低于该能量判为静音，不输出方向",
    ),
    ParamSpec(
        key="max_pose_age_ms",
        label="IMU 数据有效期",
        scope=ParamScope.RESTART_REQUIRED,
        kind="int",
        default=200,
        minimum=20,
        maximum=2000,
        step=10,
        unit="ms",
        tooltip="超过该时长未收到 IMU 数据则头动补偿降级为数组系",
    ),
    ParamSpec(
        key="algorithm",
        label="DOA 算法",
        scope=ParamScope.RESTART_REQUIRED,
        kind="choice",
        default="gcc-phat",
        choices=("gcc-phat",),
        tooltip="当前只实现 gcc-phat；其他算法在 V2.0 计划内",
    ),
)


class ParameterPanel(QWidget):
    """算法参数面板。

    信号：
        param_changed(str, object) —— 即时生效参数被修改
        restart_required(str, object) —— 需重启参数被修改（仅记录）
        apply_requested(dict) —— 用户点了"应用需重启参数"
    """

    param_changed = Signal(str, object)
    restart_required = Signal(str, object)
    apply_requested = Signal(dict)

    def __init__(
        self,
        specs: tuple[ParamSpec, ...] = DEFAULT_PARAMS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._specs = specs
        self._widgets: dict[str, QWidget] = {}
        self._live_values: dict[str, object] = {}
        self._pending: dict[str, object] = {}
        self._live_handlers: dict[str, Callable[[object], None]] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        title = QLabel("算法参数")
        title.setObjectName("sectionTitle")
        outer.addWidget(title)

        self._notice = QLabel("")
        self._notice.setWordWrap(True)
        self._notice.setVisible(False)
        self._notice.setStyleSheet(
            f"background-color: {COLORS['panel']}; color: {COLORS['amber']};"
            f" border: 1px solid {COLORS['border']}; border-radius: 4px;"
            " padding: 5px 8px;"
        )
        outer.addWidget(self._notice)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        self._form = QFormLayout(inner)
        self._form.setContentsMargins(2, 2, 2, 2)
        self._form.setSpacing(6)
        self._form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        scroll.setWidget(inner)
        outer.addWidget(scroll, stretch=1)

        for spec in specs:
            widget = self._build_widget(spec)
            self._widgets[spec.key] = widget
            label = QLabel(spec.label)
            if spec.tooltip:
                label.setToolTip(spec.tooltip)
                widget.setToolTip(spec.tooltip)
            scope_tag = "（即时）" if spec.scope is ParamScope.LIVE else "（需重启）"
            label_color = COLORS["green"] if spec.scope is ParamScope.LIVE else COLORS["amber"]
            label.setStyleSheet(f"color: {label_color};")
            row_label = QLabel(f"{spec.label}{scope_tag}")
            row_label.setStyleSheet(f"color: {label_color};")
            if spec.tooltip:
                row_label.setToolTip(spec.tooltip)
            self._form.addRow(row_label, widget)
            if spec.scope is ParamScope.LIVE:
                self._live_values[spec.key] = spec.default

        buttons = QHBoxLayout()
        self._apply_btn = QPushButton("应用需重启的参数")
        self._apply_btn.setEnabled(False)
        self._apply_btn.clicked.connect(self._on_apply)
        self._reset_btn = QPushButton("恢复默认")
        self._reset_btn.clicked.connect(self.reset_to_defaults)
        buttons.addWidget(self._apply_btn)
        buttons.addWidget(self._reset_btn)
        buttons.addStretch(1)
        outer.addLayout(buttons)

    # ---- 构建控件 ----

    def _build_widget(self, spec: ParamSpec) -> QWidget:
        if spec.kind == "choice":
            combo = QComboBox()
            combo.addItems(spec.choices)
            if spec.default in spec.choices:
                combo.setCurrentText(str(spec.default))
            combo.currentTextChanged.connect(
                lambda value, s=spec: self._on_value_changed(s, value)
            )
            return combo
        if spec.kind == "int":
            spin = QSpinBox()
            spin.setRange(int(spec.minimum), int(spec.maximum))
            spin.setSingleStep(int(spec.step) or 1)
            spin.setValue(int(spec.default))
            if spec.unit:
                spin.setSuffix(f" {spec.unit}")
            spin.valueChanged.connect(
                lambda value, s=spec: self._on_value_changed(s, value)
            )
            return spin
        spin = QDoubleSpinBox()
        spin.setRange(float(spec.minimum), float(spec.maximum))
        spin.setSingleStep(float(spec.step))
        spin.setDecimals(int(spec.decimals))
        spin.setValue(float(spec.default))
        if spec.unit:
            spin.setSuffix(f" {spec.unit}")
        spin.valueChanged.connect(
            lambda value, s=spec: self._on_value_changed(s, value)
        )
        return spin

    # ---- 交互 ----

    def _on_value_changed(self, spec: ParamSpec, value: object) -> None:
        if spec.scope is ParamScope.LIVE:
            self._live_values[spec.key] = value
            handler = self._live_handlers.get(spec.key)
            if handler is not None:
                handler(value)
            self.param_changed.emit(spec.key, value)
        else:
            self._pending[spec.key] = value
            self._refresh_notice()
            self.restart_required.emit(spec.key, value)

    def _refresh_notice(self) -> None:
        if not self._pending:
            self._notice.setVisible(False)
            self._apply_btn.setEnabled(False)
            return
        names = "、".join(self._label_of(key) for key in self._pending)
        self._notice.setText(
            f"⏸ 已修改但**尚未生效**：{names}。"
            "这些参数改变后必须停止并重新启动对应数据源才会真正应用。"
        )
        self._notice.setVisible(True)
        self._apply_btn.setEnabled(True)

    def _label_of(self, key: str) -> str:
        for spec in self._specs:
            if spec.key == key:
                return spec.label
        return key

    def _on_apply(self) -> None:
        payload = dict(self._pending)
        self._pending.clear()
        self._refresh_notice()
        self.apply_requested.emit(payload)

    # ---- 公共 API ----

    def register_live_handler(self, key: str, handler: Callable[[object], None]) -> None:
        """注册即时生效参数的处理函数（UI 内部行为，如显示增益）。"""
        self._live_handlers[key] = handler

    def live_values(self) -> dict[str, object]:
        return dict(self._live_values)

    def pending_values(self) -> dict[str, object]:
        return dict(self._pending)

    def all_values(self) -> dict[str, object]:
        """当前所有参数的完整快照（含待应用值）。"""
        from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSpinBox

        values: dict[str, object] = {}
        for key, widget in self._widgets.items():
            if isinstance(widget, QComboBox):
                values[key] = widget.currentText()
            elif isinstance(widget, QSpinBox):
                values[key] = widget.value()
            elif isinstance(widget, QDoubleSpinBox):
                values[key] = widget.value()
        return values

    def set_value(self, key: str, value: object) -> None:
        """程序化设置参数值（不触发"待应用"以外的副作用）。"""
        from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSpinBox

        widget = self._widgets.get(key)
        if widget is None:
            return
        if isinstance(widget, QComboBox):
            widget.setCurrentText(str(value))
        elif isinstance(widget, QSpinBox):
            widget.setValue(int(value))
        elif isinstance(widget, QDoubleSpinBox):
            widget.setValue(float(value))

    def reset_to_defaults(self) -> None:
        for spec in self._specs:
            self.set_value(spec.key, spec.default)

    def notice_text(self) -> str:
        """当前"未生效"提示文本。

        注意：不用 ``isVisible()`` —— 窗口未 show 时它恒为 False，
        会导致测试与程序化检查误判。这里直接看是否有待应用参数。
        """
        return self._notice.text() if self._pending else ""

    def has_pending(self) -> bool:
        return bool(self._pending)
