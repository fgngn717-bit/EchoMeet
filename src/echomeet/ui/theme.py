"""视觉主题（第 14 轮 C：专业科研 × 温柔游戏交互）。

控制台：深石墨蓝 + 清冷绿；HUD：低遮挡、克制。
颜色之外必须配合文字/图标表达状态（可访问性）。
"""

from __future__ import annotations

COLORS = {
    "bg": "#161E29",          # 深石墨蓝背景
    "panel": "#1E2938",       # 面板
    "border": "#2E3E52",      # 边框
    "text": "#DCE6F0",        # 主文本
    "muted": "#8CA0B8",       # 次级文本
    "green": "#6FD3BC",       # 清冷绿（正常/模拟标识）
    "amber": "#E8B45A",       # 琥珀（注意/未验证）
    "red": "#E06C75",         # 红（错误/高优先级）
    "purple": "#B48CE8",      # 紫（专属呼唤，V2.0 预留）
}

STYLESHEET = f"""
QMainWindow, QWidget {{
    background-color: {COLORS['bg']};
    color: {COLORS['text']};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}}
QLabel#banner {{
    background-color: {COLORS['panel']};
    color: {COLORS['green']};
    border: 1px solid {COLORS['border']};
    border-radius: 4px;
    padding: 6px 10px;
    font-weight: bold;
}}
QLabel#sectionTitle {{
    color: {COLORS['green']};
    font-weight: bold;
    padding: 4px 0;
}}
QLabel#muted {{
    color: {COLORS['muted']};
}}
QTableWidget {{
    background-color: {COLORS['panel']};
    gridline-color: {COLORS['border']};
    border: 1px solid {COLORS['border']};
}}
QHeaderView::section {{
    background-color: {COLORS['bg']};
    color: {COLORS['muted']};
    border: 1px solid {COLORS['border']};
    padding: 4px;
}}
QPushButton {{
    background-color: {COLORS['panel']};
    border: 1px solid {COLORS['border']};
    border-radius: 4px;
    padding: 6px 14px;
}}
QPushButton:hover {{
    border-color: {COLORS['green']};
    color: {COLORS['green']};
}}
QPushButton:disabled {{
    color: {COLORS['muted']};
}}
QPlainTextEdit {{
    background-color: {COLORS['panel']};
    border: 1px solid {COLORS['border']};
    font-family: "Consolas", "Courier New", monospace;
    font-size: 12px;
}}
QFrame#placeholder {{
    background-color: {COLORS['panel']};
    border: 1px dashed {COLORS['border']};
    border-radius: 6px;
}}
"""


def apply_theme(app) -> None:
    """为 QApplication 应用深色科研主题。"""
    app.setStyleSheet(STYLESHEET)