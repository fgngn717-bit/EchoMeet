"""视觉主题（第 14 轮 C：专业科研 × 温柔游戏交互）。

控制台：深石墨蓝 + 清冷绿；HUD：低遮挡、克制。
颜色之外必须配合文字/图标表达状态（可访问性）。

P5 视觉升级：加入**层次化的表面色**（背景/面板/卡片/悬浮）、强调色、
圆角与间距体系，让页面从"能用"变成"好看"。
"""

from __future__ import annotations

COLORS = {
    # —— 表面层次（从深到浅，形成纵深）——
    "bg": "#0F1620",          # 最底层背景
    "panel": "#18222F",       # 面板
    "card": "#1E2A38",        # 卡片（嵌入面板的内层）
    "card_alt": "#243244",    # 卡片高亮态
    "border": "#2C3E52",      # 边框
    "border_soft": "#22303F",  # 弱边框（内部分隔线）
    # —— 文本 ——
    "text": "#E3ECF5",        # 主文本
    "text_dim": "#A8BACE",    # 次级文本
    "muted": "#7E93AB",       # 弱化文本
    # —— 语义色 ——
    "green": "#5FD3B4",       # 清冷绿（正常/实时数据）
    "amber": "#E8B45A",       # 琥珀（注意/模拟数据）
    "blue": "#5AA9E6",        # 蓝（回放数据）
    "red": "#E8707A",         # 红（错误/高优先级）
    "purple": "#B48CE8",      # 紫（专属呼唤，V2.0 预留）
    "cyan": "#4FD1C5",        # 青（次要强调）
    # —— 渐变端点 ——
    "accent_a": "#5FD3B4",
    "accent_b": "#4FA8E8",
}

#: 间距体系（px）：8 的倍数，保持节奏统一
SPACING = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24}

#: 圆角半径
RADIUS = {"sm": 4, "md": 8, "lg": 12}


def _gradients() -> str:
    """渐变与装饰性样式（QSS 支持 qlineargradient）。"""
    return f"""
    QFrame#card {{
        background-color: {COLORS['card']};
        border: 1px solid {COLORS['border_soft']};
        border-radius: {RADIUS['md']}px;
    }}
    QFrame#cardFlat {{
        background-color: {COLORS['card']};
        border: none;
        border-radius: {RADIUS['md']}px;
    }}
    QLabel#cardTitle {{
        color: {COLORS['text_dim']};
        font-size: 11px;
        font-weight: 600;
        letter-spacing: 1px;
        padding: 2px 0;
    }}
    QLabel#hero {{
        color: {COLORS['text']};
        font-size: 15px;
        font-weight: 600;
    }}
    QLabel#heroSub {{
        color: {COLORS['muted']};
        font-size: 12px;
    }}
    QFrame#accentLine {{
        background-color: {COLORS['accent_a']};
        border: none;
        border-radius: 1px;
        max-height: 2px;
    }}
    QLabel#pill {{
        background-color: {COLORS['card_alt']};
        color: {COLORS['text_dim']};
        border: 1px solid {COLORS['border']};
        border-radius: 10px;
        padding: 3px 10px;
        font-size: 11px;
    }}
    QToolTip {{
        background-color: {COLORS['card']};
        color: {COLORS['text']};
        border: 1px solid {COLORS['border']};
        padding: 4px 7px;
        border-radius: 4px;
    }}
    QTableWidget::item:selected {{
        background-color: {COLORS['card_alt']};
        color: {COLORS['text']};
    }}
    QTableCornerButton::section {{
        background-color: {COLORS['panel']};
        border: none;
    }}
    QTabWidget::pane {{
        border: 1px solid {COLORS['border_soft']};
        border-radius: {RADIUS['md']}px;
        top: -1px;
        background-color: {COLORS['panel']};
    }}
    QTabBar::tab {{
        background: transparent;
        color: {COLORS['muted']};
        padding: 8px 18px;
        margin-right: 2px;
        border: none;
        border-bottom: 2px solid transparent;
        font-size: 13px;
    }}
    QTabBar::tab:hover {{
        color: {COLORS['text_dim']};
    }}
    QTabBar::tab:selected {{
        color: {COLORS['green']};
        border-bottom: 2px solid {COLORS['green']};
        font-weight: 600;
    }}
    QGroupBox {{
        background-color: {COLORS['card']};
        border: 1px solid {COLORS['border_soft']};
        border-radius: {RADIUS['md']}px;
        margin-top: 14px;
        padding: 10px 12px 12px 12px;
        font-weight: 600;
        color: {COLORS['text_dim']};
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        subcontrol-position: top left;
        left: 12px;
        padding: 0 6px;
        color: {COLORS['green']};
    }}
    QSlider::groove:horizontal {{
        height: 4px;
        background: {COLORS['border']};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {COLORS['green']};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        background: {COLORS['green']};
        width: 12px;
        height: 12px;
        margin: -5px 0;
        border-radius: 6px;
    }}
    QSlider::handle:horizontal:hover {{
        background: {COLORS['accent_b']};
    }}
    QCheckBox {{
        spacing: 8px;
        color: {COLORS['text_dim']};
    }}
    QCheckBox::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1px solid {COLORS['border']};
        background-color: {COLORS['bg']};
    }}
    QCheckBox::indicator:checked {{
        background-color: {COLORS['green']};
        border-color: {COLORS['green']};
    }}
    QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
        background-color: {COLORS['bg']};
        border: 1px solid {COLORS['border']};
        border-radius: {RADIUS['sm']}px;
        padding: 5px 8px;
        color: {COLORS['text']};
        selection-background-color: {COLORS['accent_b']};
    }}
    QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{
        border-color: {COLORS['green']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 18px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {COLORS['card']};
        border: 1px solid {COLORS['border']};
        selection-background-color: {COLORS['accent_b']};
        color: {COLORS['text']};
    }}
    QSpinBox::up-button, QDoubleSpinBox::up-button,
    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        background: {COLORS['card_alt']};
        border: none;
        width: 14px;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 9px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {COLORS['border']};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {COLORS['muted']};
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{
        height: 0;
        width: 0;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 9px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {COLORS['border']};
        border-radius: 4px;
        min-width: 24px;
    }}
    QStatusBar {{
        background-color: {COLORS['panel']};
        color: {COLORS['muted']};
        border-top: 1px solid {COLORS['border_soft']};
    }}
    QStatusBar::item {{ border: none; }}
    """


STYLESHEET = f"""
    QMainWindow, QWidget {{
        background-color: {COLORS['bg']};
        color: {COLORS['text']};
        font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
        font-size: 13px;
    }}
    QLabel#banner {{
        background-color: {COLORS['panel']};
        color: {COLORS['green']};
        border: 1px solid {COLORS['border_soft']};
        border-left: 3px solid {COLORS['green']};
        border-radius: {RADIUS['sm']}px;
        padding: 9px 13px;
        font-weight: 600;
    }}
    QLabel#sectionTitle {{
        color: {COLORS['text_dim']};
        font-size: 11px;
        font-weight: 600;
        letter-spacing: 1px;
        padding: 2px 0;
    }}
    QLabel#muted {{
        color: {COLORS['muted']};
    }}
    QTableWidget {{
        background-color: {COLORS['card']};
        gridline-color: {COLORS['border_soft']};
        border: 1px solid {COLORS['border_soft']};
        border-radius: {RADIUS['sm']}px;
        alternate-background-color: {COLORS['panel']};
        selection-background-color: {COLORS['card_alt']};
    }}
    QHeaderView::section {{
        background-color: {COLORS['panel']};
        color: {COLORS['text_dim']};
        border: none;
        border-bottom: 1px solid {COLORS['border']};
        padding: 7px 8px;
        font-weight: 600;
    }}
    QPushButton {{
        background-color: {COLORS['card']};
        border: 1px solid {COLORS['border']};
        border-radius: {RADIUS['sm']}px;
        padding: 6px 15px;
        color: {COLORS['text_dim']};
    }}
    QPushButton:hover {{
        background-color: {COLORS['card_alt']};
        border-color: {COLORS['accent_a']};
        color: {COLORS['text']};
    }}
    QPushButton:pressed {{
        background-color: {COLORS['panel']};
    }}
    QPushButton:disabled {{
        color: {COLORS['muted']};
        background-color: {COLORS['panel']};
        border-color: {COLORS['border_soft']};
    }}
    QPushButton:checked {{
        background-color: {COLORS['card_alt']};
        border-color: {COLORS['accent_a']};
        color: {COLORS['accent_a']};
    }}
    QPushButton#primary {{
        background-color: {COLORS['accent_a']};
        border: 1px solid {COLORS['accent_a']};
        color: #0F1620;
        font-weight: 600;
    }}
    QPushButton#primary:hover {{
        background-color: {COLORS['cyan']};
        border-color: {COLORS['cyan']};
        color: #0F1620;
    }}
    QPushButton#primary:disabled {{
        background-color: {COLORS['panel']};
        border-color: {COLORS['border_soft']};
        color: {COLORS['muted']};
    }}
    QPushButton#danger {{
        background-color: transparent;
        border: 1px solid {COLORS['red']};
        color: {COLORS['red']};
    }}
    QPushButton#danger:hover {{
        background-color: rgba(232, 112, 122, 0.14);
    }}
    QPlainTextEdit, QTextEdit {{
        background-color: {COLORS['card']};
        border: 1px solid {COLORS['border_soft']};
        border-radius: {RADIUS['sm']}px;
        font-family: "Cascadia Mono", "Consolas", "Courier New", monospace;
        font-size: 12px;
        color: {COLORS['text_dim']};
        selection-background-color: {COLORS['accent_b']};
    }}
    QFrame#placeholder {{
        background-color: {COLORS['card']};
        border: 1px dashed {COLORS['border']};
        border-radius: {RADIUS['md']}px;
    }}
    {_gradients()}
    """


def apply_theme(app) -> None:
    """为 QApplication 应用深色科研主题。"""
    app.setStyleSheet(STYLESHEET)
