"""实时数据视图组件（P5 任务 1）：波形、频谱、DOA 极坐标、IMU 姿态。

设计原则：
- **纯 QPainter 绘制**，不依赖 QtCharts —— 高频刷新下开销可控，
  且与 HUD 雷达风格一致；
- **只在有数据时重绘**，UI 线程不做任何 FFT/解码（算法在 worker）；
- **空状态必须诚实**：无数据时画"等待数据"，绝不画假波形；
- 所有组件都提供 ``push_*`` 接口供 worker 通过 Qt Signal 投递，
  也可以直接调用（测试友好）。

三个组件的接口都是"喂数据 → 重绘"，不持有算法状态。
"""

from __future__ import annotations

import math
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from echomeet.core.angles import circular_distance
from echomeet.ui.theme import COLORS, RADIUS


class _BasePlot(QWidget):
    """带空状态与标题的绘图基类。"""

    def __init__(
        self,
        title: str,
        empty_text: str = "等待数据（未启动数据源）",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._empty_text = empty_text
        self._has_data = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(90)

    def has_data(self) -> bool:
        return self._has_data

    def clear(self) -> None:
        """清空数据回到空状态（切换实验/停止数据源时必须调用）。"""
        self._has_data = False
        self.update()

    def _draw_frame(self, painter: QPainter) -> QRectF:
        """画标题与边框，返回可绘制内容区。"""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        # 卡片底色 + 细边框
        painter.fillRect(rect, QColor(COLORS["card"]))
        painter.setPen(QPen(QColor(COLORS["border_soft"]), 1))
        painter.drawRoundedRect(
            rect.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS["md"], RADIUS["md"]
        )

        font = QFont(self.font())
        font.setPointSize(9)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["text_dim"]))
        painter.drawText(
            QRectF(rect.left() + 11, rect.top() + 5, rect.width() - 22, 16),
            Qt.AlignmentFlag.AlignLeft,
            self._title,
        )
        # 标题下的强调短线
        accent = QRectF(rect.left() + 11, rect.top() + 22, 26, 2)
        painter.fillRect(accent, QColor(COLORS["accent_a"]))
        return rect.adjusted(12, 30, -12, -10)

    def _draw_grid(self, painter: QPainter, area: QRectF, rows: int = 4) -> None:
        """画淡网格线（增加可读性，不喧宾夺主）。"""
        painter.setPen(QPen(QColor(COLORS["border_soft"]), 1, Qt.PenStyle.DotLine))
        for index in range(1, rows + 1):
            y = area.top() + area.height() * index / (rows + 1)
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))

    def _draw_empty(self, painter: QPainter, area: QRectF) -> None:
        painter.setPen(QColor(COLORS["muted"]))
        font = QFont(self.font())
        font.setPointSize(9)
        painter.setFont(font)
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self._empty_text)


class WaveformPlot(_BasePlot):
    """多通道时域波形（每通道一条线，纵向等分）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            "实时波形（原始时域）",
            "等待音频（未启动数据源 / 未接入麦克风阵列）",
            parent,
        )
        self._channels: list[deque[float]] = []
        self._channel_count = 0
        self._sample_rate = 16000
        self._gain = 1.0
        self._comparison_labels: tuple[str, ...] = ()

    def configure(self, channel_count: int, sample_rate: int = 16000, *, comparison_labels: tuple[str, ...] = ()) -> None:
        """设定通道数与采样率（设备接入或会话切换时调用）。"""
        self._channel_count = max(1, int(channel_count))
        self._sample_rate = max(1, int(sample_rate))
        self._channels = [deque(maxlen=512) for _ in range(self._channel_count)]
        self._comparison_labels = comparison_labels
        if comparison_labels:
            window_ms = 512_000 / self._sample_rate
            self._title = f"双麦波形（同步 {window_ms:g} ms · 共用幅度刻度）"
            self._empty_text = "等待 ESP32 的两路独立音频"
        else:
            self._title = "实时波形（原始时域）"
            self._empty_text = "等待音频（未启动数据源 / 未接入麦克风阵列）"
        self._has_data = False
        self.update()

    def push_samples(self, samples) -> None:
        """喂入一块多通道采样（形状 ``(n, channels)`` 或一维单通道）。"""
        import numpy as np

        array = np.asarray(samples, dtype=float)
        if array.ndim == 1:
            array = array.reshape(-1, 1)
        if array.size == 0:
            return
        if len(self._channels) != array.shape[1]:
            self.configure(array.shape[1], self._sample_rate, comparison_labels=self._comparison_labels)
        # 每通道只保留最后 512 点，超出自动淘汰（不无限增长）
        for ch in range(array.shape[1]):
            self._channels[ch].extend(array[:, ch].tolist())
        self._has_data = True
        self.update()

    def set_gain(self, gain: float) -> None:
        self._gain = max(0.01, float(gain))
        self.update()

    def set_comparison_labels(self, labels: tuple[str, ...]) -> None:
        self._comparison_labels = labels
        self.update()

    @property
    def channel_count(self) -> int:
        return self._channel_count

    def clear(self) -> None:
        for channel in self._channels:
            channel.clear()
        super().clear()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        area = self._draw_frame(painter)
        if not self._has_data or not self._channels:
            self._draw_empty(painter, area)
            painter.end()
            return

        count = len(self._channels)
        lane_height = area.height() / count
        lanes = [list(channel) for channel in self._channels]
        shared_peak = None
        if self._comparison_labels:
            # Remove DC for display only. Keep both channels on the same amplitude scale.
            for index, samples in enumerate(lanes):
                if samples:
                    offset = sum(samples) / len(samples)
                    lanes[index] = [value - offset for value in samples]
            shared_peak = max(1e-9, max((abs(value) for samples in lanes for value in samples), default=0.0))
        for index, values in enumerate(lanes):
            top = area.top() + index * lane_height
            mid = top + lane_height / 2
            lane = QRectF(area.left(), top, area.width(), lane_height)

            # 通道分隔线（淡）
            if index > 0:
                painter.setPen(
                    QPen(QColor(COLORS["border_soft"]), 1, Qt.PenStyle.DotLine)
                )
                painter.drawLine(
                    QPointF(area.left(), top), QPointF(area.right(), top)
                )
            # 中线
            painter.setPen(QPen(QColor(COLORS["border"]), 1, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(area.left(), mid), QPointF(area.right(), mid))

            if len(values) < 2:
                continue
            peak = shared_peak if shared_peak is not None else max(1e-9, max(abs(v) for v in values))
            scale = (lane_height / 2 - 3) / peak * self._gain
            step = area.width() / max(1, len(values) - 1)
            points = [
                QPointF(area.left() + i * step, mid - v * scale)
                for i, v in enumerate(values)
            ]
            painter.save()
            painter.setClipRect(lane)

            # 波形下方渐变填充（增强视觉冲击，仍以线为主）
            fill = QPolygonF(points + [
                QPointF(area.right(), mid),
                QPointF(area.left(), mid),
            ])
            gradient = QLinearGradient(
                QPointF(0, top), QPointF(0, top + lane_height)
            )
            green = QColor(COLORS["green"])
            gradient.setColorAt(0.0, QColor(green.red(), green.green(), green.blue(), 34))
            gradient.setColorAt(0.5, QColor(green.red(), green.green(), green.blue(), 8))
            gradient.setColorAt(1.0, QColor(green.red(), green.green(), green.blue(), 34))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(gradient)
            painter.drawPolygon(fill)

            # 波形线
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(COLORS["green"]), 1.3))
            painter.drawPolyline(QPolygonF(points))
            painter.restore()

            # CH 标签（带底片，避免与波形重叠看不清）
            font = QFont(self.font())
            font.setPointSize(8)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            label = self._comparison_labels[index] if index < len(self._comparison_labels) else f"CH{index}"
            label_width = painter.fontMetrics().horizontalAdvance(label) + 10
            label_rect = QRectF(area.left() + 3, top + 3, label_width, 13)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["bg"]))
            painter.drawRoundedRect(label_rect, 3, 3)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(
                label_rect,
                Qt.AlignmentFlag.AlignCenter,
                label,
            )
            painter.setPen(Qt.PenStyle.NoPen)
        painter.end()


class SpectrumPlot(_BasePlot):
    """频谱柱状图（由 worker 算好幅度谱后喂入，UI 不做 FFT）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            "频谱（幅度，dB）",
            "等待频谱数据（算法在 worker 计算，UI 仅渲染）",
            parent,
        )
        self._magnitudes: deque[float] = deque(maxlen=128)
        self._peak_freq = 0.0
        self._peak_db = 0.0

    def push_spectrum(self, magnitudes_db, *, peak_freq_hz: float = 0.0) -> None:
        """喂入已算好的幅度谱（dB）。**不接受原始时域**，避免 UI 做 FFT。"""
        import numpy as np

        array = np.asarray(magnitudes_db, dtype=float).ravel()
        if array.size == 0:
            return
        # 降采样到 128 柱（保持形状，取每段最大值）
        target = 128
        if array.size > target:
            factor = array.size // target
            trimmed = array[: factor * target].reshape(target, factor)
            array = trimmed.max(axis=1)
        self._magnitudes = deque(array.tolist(), maxlen=target)
        self._peak_db = float(array.max())
        self._peak_freq = float(peak_freq_hz)
        self._has_data = True
        self.update()

    def clear(self) -> None:
        self._magnitudes.clear()
        super().clear()

    @property
    def peak_frequency_hz(self) -> float:
        return self._peak_freq

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        area = self._draw_frame(painter)
        if not self._has_data or not self._magnitudes:
            self._draw_empty(painter, area)
            painter.end()
            return

        values = list(self._magnitudes)
        floor = min(values) - 3.0
        ceiling = max(values) + 3.0
        span = max(1.0, ceiling - floor)
        width = area.width() / len(values)

        # 背景网格（dB 参考线）
        self._draw_grid(painter, area, rows=3)

        for i, value in enumerate(values):
            ratio = (value - floor) / span
            height = max(1.0, ratio * area.height())
            x = area.left() + i * width
            y = area.bottom() - height
            bar = QRectF(x, y, max(1.0, width - 0.55), height)
            if ratio > 0.62:
                gradient = QLinearGradient(
                    QPointF(0, area.bottom()), QPointF(0, y)
                )
                top_color = QColor(COLORS["green"])
                gradient.setColorAt(0.0, QColor(top_color.red(), top_color.green(), top_color.blue(), 60))
                gradient.setColorAt(1.0, top_color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gradient)
                painter.drawRect(bar)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                # 低能量柱用半透明，形成"频谱裙边"层次感
                muted = QColor(COLORS["muted"])
                muted.setAlpha(150 if ratio > 0.3 else 90)
                painter.fillRect(bar, muted)

        # 峰值标记线
        if self._peak_freq > 0:
            peak_index = 0
            best = -1e18
            for i, value in enumerate(values):
                if value > best:
                    best = value
                    peak_index = i
            peak_x = area.left() + (peak_index + 0.5) * width
            painter.setPen(QPen(QColor(COLORS["amber"]), 1, Qt.PenStyle.DashLine))
            painter.drawLine(
                QPointF(peak_x, area.top()), QPointF(peak_x, area.bottom())
            )
            # 峰值标签带底片
            label = QRectF(
                min(peak_x + 5, area.right() - 148), area.top() + 4, 148, 15
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["bg"]))
            painter.drawRoundedRect(label, 3, 3)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(COLORS["amber"]))
            font = QFont(self.font())
            font.setPointSize(9)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.drawText(
                label,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f" ▲ {self._peak_freq:.0f} Hz / {self._peak_db:.1f} dB",
            )
        painter.end()


class DoaPolarPlot(_BasePlot):
    """DOA 极坐标：数组系与头系两条射线，直观看出头动补偿效果。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("方向估计（0°=正前，左为正）", "等待方向估计", parent)
        self._array_deg: float | None = None
        self._mirror_array_deg: float | None = None
        self._head_deg: float | None = None
        self._world_deg: float | None = None
        self._confidence = 0.0
        self._valid = False

    def push_estimate(
        self,
        *,
        array_deg: float | None,
        mirror_array_deg: float | None = None,
        head_deg: float | None = None,
        world_deg: float | None = None,
        confidence: float = 0.0,
        valid: bool = True,
    ) -> None:
        self._array_deg = array_deg
        self._mirror_array_deg = mirror_array_deg
        self._head_deg = head_deg
        self._world_deg = world_deg
        # reliability 在 valid=False 时可能是 None（无效事件没有可靠性），
        # 这里必须容错，不能因 None 抛 TypeError。
        self._confidence = float(confidence) if confidence is not None else 0.0
        self._valid = bool(valid) and array_deg is not None
        self._has_data = True
        self.update()

    def clear(self) -> None:
        self._array_deg = None
        self._mirror_array_deg = None
        self._head_deg = None
        self._world_deg = None
        self._valid = False
        self._confidence = 0.0
        super().clear()

    @staticmethod
    def _angle_point(center: QPointF, radius: float, angle_deg: float) -> QPointF:
        rad = math.radians(angle_deg)
        return QPointF(center.x() - radius * math.sin(rad), center.y() - radius * math.cos(rad))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        area = self._draw_frame(painter)
        if not self._has_data:
            self._draw_empty(painter, area)
            painter.end()
            return

        side = min(area.width(), area.height() - 16)
        rect = QRectF(
            area.center().x() - side / 2,
            area.top() + (area.height() - 16 - side) / 2,
            side,
            side,
        )
        center = rect.center()
        radius = side / 2 - 4

        # 同心环（0.33 / 0.66 / 1.0），营造声呐仪表感
        for ratio in (0.33, 0.66, 1.0):
            ring = QRectF(
                center.x() - radius * ratio,
                center.y() - radius * ratio,
                radius * ratio * 2,
                radius * ratio * 2,
            )
            painter.setPen(
                QPen(
                    QColor(COLORS["border"] if ratio == 1.0 else COLORS["border_soft"]),
                    1,
                    Qt.PenStyle.SolidLine if ratio == 1.0 else Qt.PenStyle.DotLine,
                )
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(ring)

        # 十字轴 + 对角淡线
        painter.setPen(QPen(QColor(COLORS["border_soft"]), 1, Qt.PenStyle.DotLine))
        for angle in (45, 135, 225, 315):
            painter.drawLine(center, self._angle_point(center, radius, angle))
        painter.setPen(QPen(QColor(COLORS["border"]), 1))
        painter.drawLine(
            QPointF(center.x(), rect.top()), QPointF(center.x(), rect.bottom())
        )
        painter.drawLine(
            QPointF(rect.left(), center.y()), QPointF(rect.right(), center.y())
        )

        # 方位刻度文字（0°/±90°/180°）
        font = QFont(self.font())
        font.setPointSize(8)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["muted"]))
        for angle, label in ((0, "0°"), (90, "90°"), (-90, "-90°"), (180, "180°")):
            point = self._angle_point(center, radius + 2, angle)
            painter.drawText(
                QRectF(point.x() - 14, point.y() - 7, 28, 14),
                Qt.AlignmentFlag.AlignCenter,
                label,
            )

        if not self._valid:
            self._draw_empty(painter, area)
            painter.setPen(QColor(COLORS["amber"]))
            font = QFont(self.font())
            font.setPointSize(9)
            painter.setFont(font)
            painter.drawText(
                QRectF(area.left(), area.bottom() - 16, area.width(), 14),
                Qt.AlignmentFlag.AlignCenter,
                "未知（不输出猜测值）",
            )
            painter.end()
            return

        def ray(angle_deg: float, color: str, length_ratio: float = 1.0) -> None:
            end = self._angle_point(center, radius * length_ratio, angle_deg)
            # 射线到端点做渐变，端点更亮（视觉引导）
            gradient = QLinearGradient(center, end)
            base = QColor(color)
            gradient.setColorAt(0.0, QColor(base.red(), base.green(), base.blue(), 70))
            gradient.setColorAt(1.0, base)
            painter.setPen(
                QPen(
                    gradient, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
                )
            )
            painter.drawLine(center, end)
            # 端点光晕
            glow = QColor(base)
            glow.setAlpha(60)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(end, 8.0, 8.0)
            painter.setBrush(base)
            painter.drawEllipse(end, 4.0, 4.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)

        # 数组系用琥珀（未补偿），头系用绿（补偿后）；世界系用蓝
        if self._array_deg is not None:
            ray(self._array_deg, COLORS["amber"])
            if self._mirror_array_deg is not None and circular_distance(self._array_deg, self._mirror_array_deg) > 0:
                ray(self._mirror_array_deg, COLORS["amber"])
        if self._head_deg is not None:
            ray(self._head_deg, COLORS["green"], 0.85)
        if self._world_deg is not None:
            ray(self._world_deg, COLORS["blue"], 0.7)

        # 中心点
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["text_dim"]))
        painter.drawEllipse(center, 2.5, 2.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # 度值脚注（带底片，避免压住图形）
        parts = []
        if self._array_deg is not None:
            if self._mirror_array_deg is not None and circular_distance(self._array_deg, self._mirror_array_deg) > 0:
                parts.append(f"前后候选 {self._array_deg:+.1f}° / {self._mirror_array_deg:+.1f}°")
            else:
                parts.append(f"阵列 {self._array_deg:+.1f}°")
        if self._head_deg is not None:
            parts.append(f"头系 {self._head_deg:+.1f}°")
        if self._world_deg is not None:
            parts.append(f"世界 {self._world_deg:+.1f}°")
        parts.append(f"置信 {self._confidence:.2f}")
        footer = QRectF(area.left(), area.bottom() - 15, area.width(), 15)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["card"]))
        painter.drawRoundedRect(footer.adjusted(2, 0, -2, 0), 3, 3)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QColor(COLORS["text_dim"]))
        font.setPointSize(9)
        painter.setFont(font)
        painter.drawText(footer, Qt.AlignmentFlag.AlignCenter, "  ".join(parts))
        painter.end()


class ImuPosePlot(_BasePlot):
    """IMU 姿态：三个通道的滚动条式指示 + 数值。"""

    _AXES = (("roll", -180.0, 180.0), ("pitch", -90.0, 90.0), ("yaw", -180.0, 180.0))

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("IMU 姿态（roll / pitch / yaw）", "等待 IMU 数据", parent)
        self._values: dict[str, float | None] = {
            "roll": None,
            "pitch": None,
            "yaw": None,
        }
        self._age_ms: int | None = None

    def push_pose(
        self, *, roll_deg: float, pitch_deg: float, yaw_deg: float, age_ms: int = 0
    ) -> None:
        # 各轴可能为 None（缺失的姿态分量）——按"未知"处理而不是抛异常
        self._values = {
            "roll": None if roll_deg is None else float(roll_deg),
            "pitch": None if pitch_deg is None else float(pitch_deg),
            "yaw": None if yaw_deg is None else float(yaw_deg),
        }
        self._age_ms = int(age_ms)
        self._has_data = True
        self.update()

    def clear(self) -> None:
        self._values = {"roll": None, "pitch": None, "yaw": None}
        self._age_ms = None
        super().clear()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        area = self._draw_frame(painter)
        if not self._has_data:
            self._draw_empty(painter, area)
            painter.end()
            return

        lane = area.height() / len(self._AXES)
        font = QFont(self.font())
        font.setPointSize(9)

        for index, (name, low, high) in enumerate(self._AXES):
            top = area.top() + index * lane
            label_w = 40
            value_w = 46
            bar = QRectF(
                area.left() + label_w,
                top + lane / 2 - 5,
                area.width() - label_w - value_w - 6,
                10,
            )

            # 轨道（圆角底槽）
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["bg"]))
            painter.drawRoundedRect(bar, 5, 5)

            # 中心零线
            mid_x = bar.center().x()
            painter.setPen(QPen(QColor(COLORS["border"]), 1, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(mid_x, bar.top() - 2), QPointF(mid_x, bar.bottom() + 2))

            # 轴名（等宽对齐）
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(
                QColor(COLORS["text_dim"] if self._values[name] is not None else COLORS["muted"])
            )
            painter.drawText(
                QRectF(area.left(), top, label_w - 4, lane),
                Qt.AlignmentFlag.AlignVCenter,
                name.upper(),
            )

            value = self._values[name]
            if value is None:
                painter.setPen(QColor(COLORS["muted"]))
                painter.drawText(
                    QRectF(bar.right() + 4, top, value_w, lane),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                    "—",
                )
                continue

            ratio = min(1.0, max(0.0, (value - low) / (high - low)))
            fill_right = bar.left() + ratio * bar.width()
            # 从中心到当前值的填充（正负方向一目了然）
            if fill_right >= mid_x:
                span = QRectF(mid_x, bar.top(), fill_right - mid_x, bar.height())
                color = QColor(COLORS["green"])
            else:
                span = QRectF(fill_right, bar.top(), mid_x - fill_right, bar.height())
                color = QColor(COLORS["blue"])
            if span.width() > 0.5:
                gradient = QLinearGradient(
                    QPointF(span.left(), 0), QPointF(span.right(), 0)
                )
                gradient.setColorAt(0.0, QColor(color.red(), color.green(), color.blue(), 90))
                gradient.setColorAt(1.0, color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gradient)
                painter.drawRoundedRect(span, 5, 5)

            # 当前值指针（带光晕）
            glow = QColor(color)
            glow.setAlpha(70)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(fill_right, bar.center().y()), 7.5, 7.5)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(fill_right, bar.center().y()), 4.0, 4.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)

            # 数值
            font.setWeight(QFont.Weight.Normal)
            painter.setFont(font)
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(
                QRectF(bar.right() + 4, top, value_w, lane),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                f"{value:+.1f}°",
            )

        if self._age_ms is not None:
            painter.setPen(
                QColor(COLORS["amber"] if self._age_ms > 200 else COLORS["muted"])
            )
            font = QFont(self.font())
            font.setPointSize(8)
            painter.setFont(font)
            painter.drawText(
                QRectF(area.left(), area.bottom() - 12, area.width(), 12),
                Qt.AlignmentFlag.AlignRight,
                f"数据龄 {self._age_ms} ms" + ("（已过期，补偿将降级）" if self._age_ms > 200 else ""),
            )
        painter.end()


class StatusLamp(QWidget):
    """一个带文字的状态灯（可访问性：颜色之外必有文字）。

    视觉：胶囊底 + 发光圆点。圆点外圈是半透明"光晕"，
    让"运行中"这类状态在远处也能被一眼捕捉。
    """

    clicked = Signal()

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._label = label
        self._text = "未知"
        self._color = COLORS["muted"]
        self.setFixedHeight(28)
        self.setMinimumWidth(168)

    def set_state(self, text: str, color: str) -> None:
        self._text = text
        self._color = color
        self.setToolTip(f"{self._label}：{text}")
        self.update()

    @property
    def state_text(self) -> str:
        return self._text

    def mousePressEvent(self, event) -> None:
        self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())

        # 胶囊底
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["card"]))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)

        # 圆点光晕 + 实心点
        center = QPointF(16, rect.center().y())
        glow = QColor(self._color)
        glow.setAlpha(55)
        painter.setBrush(glow)
        painter.drawEllipse(center, 7.0, 7.0)
        painter.setBrush(QColor(self._color))
        painter.drawEllipse(center, 4.0, 4.0)

        # 文字（标签弱化 + 状态突出）
        font = QFont(self.font())
        font.setPointSize(9)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["muted"]))
        label_w = painter.fontMetrics().horizontalAdvance(self._label + "：")
        painter.drawText(
            QRectF(27, 0, label_w, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"{self._label}：",
        )
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(self._color))
        painter.drawText(
            QRectF(27 + label_w, 0, rect.width() - label_w - 32, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._text,
        )
        painter.end()
