"""隐私与账户面板（P7 页面骨架，接口预留）。

**当前状态**：硬件与账户系统未就绪，本面板**只做页面与本地状态管理**，
不实现真正的鉴权。所有需要真实权限判断的地方都返回"未实现"，
**绝不显示假的"已登录/已授权"**。

接口预留（账户系统就绪后接入）：
- :class:`AccountService` 的 ``current_user()`` / ``login()`` / ``logout()``；
- :class:`PrivacySettings` 的持久化读写（JSON 配置文件）；
- 权限判定统一走 ``PermissionGate``，页面只呈现结果。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from enum import Enum
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from echomeet.ui.theme import COLORS


class AccountRole(str, Enum):
    """账户角色（账户系统未实现时的占位定义）。"""

    ADMIN = "admin"
    MEMBER = "member"
    GUEST = "guest"


@dataclass
class PrivacySettings:
    """隐私与录制设置（本地持久化，不上传）。"""

    research_mode: bool = False
    recording_authorized: bool = False
    allow_audio_persistence: bool = False
    allow_video_persistence: bool = False
    allow_imu_persistence: bool = False
    mask_face_in_video: bool = True
    retain_days: int = 30
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "PrivacySettings":
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path | str) -> "PrivacySettings":
        path = Path(path)
        if not path.exists():
            return cls()
        try:
            return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, TypeError):
            return cls()


@dataclass
class AccountState:
    """当前账户状态。

    ``authenticated`` 恒为 False —— 账户系统尚未实现，
    页面据此显示"未登录"，**不假装已登录**。
    """

    username: str = ""
    role: AccountRole = AccountRole.GUEST
    authenticated: bool = False
    reason: str = "账户系统未实现（P7 待接入）"

    def describe(self) -> str:
        if not self.authenticated:
            return f"未登录（{self.reason}）"
        return f"{self.username}（{self.role.value}）"


class PermissionGate:
    """权限判定（接口预留）。

    当前全部返回"未授权"，因为账户系统未实现。
    后续接入时只需替换这里，页面逻辑不用改。
    """

    def __init__(self, state: AccountState | None = None, accounts=None) -> None:
        self._state = state or AccountState()
        self.accounts=accounts

    @property
    def state(self) -> AccountState:
        return self._state

    def can(self, action: str) -> bool:
        """当前一律 False（账户系统未实现 → 无授权）。"""
        if self.accounts is None or self.accounts.current_user() is None:
            return False
        from echomeet.accounts.store import Role
        if action in ("开始录制原始音频", "开始录制原始视频"):
            return action != "开始录制原始视频"
        return self.accounts.current_user().role is Role.ADMIN

    def reason(self, action: str) -> str:
        if self.accounts is not None:
            return "允许（录制仍须本次参与者授权）" if self.can(action) else "未登录、权限不足或功能尚未支持"
        return f"「{action}」需要账户系统授权；当前未实现，一律拒绝。"


class PrivacyPanel(QWidget):
    """隐私控制与账户状态面板（接口预留）。"""

    settings_changed = Signal(object)  # PrivacySettings
    account_changed = Signal(object)

    def __init__(
        self,
        settings_path: Path | str | None = None,
        parent: QWidget | None = None,
        accounts=None,
    ) -> None:
        super().__init__(parent)
        self._path = Path(settings_path) if settings_path else None
        self._settings = (
            PrivacySettings.load(self._path) if self._path else PrivacySettings()
        )
        self._accounts=accounts
        self._gate = PermissionGate(accounts=accounts)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # ---- 账户状态 ----
        account_group = QGroupBox("账户与角色")
        account_form = QFormLayout(account_group)
        self._account_label = QLabel(self._gate.state.describe())
        self._account_label.setStyleSheet(f"color: {COLORS['amber']};")
        account_form.addRow("当前状态：", self._account_label)

        self._username_edit = QLineEdit()
        self._username_edit.setPlaceholderText("账户系统未实现（占位输入框）")
        self._username_edit.setEnabled(False)
        account_form.addRow("用户名：", self._username_edit)

        self._password_edit = QLineEdit()
        self._password_edit.setPlaceholderText("账户系统未实现（占位输入框）")
        self._password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._password_edit.setEnabled(False)
        account_form.addRow("口令：", self._password_edit)

        role_row = QHBoxLayout()
        self._role_combo = QComboBox()
        self._role_combo.addItems(["admin", "member", "guest"])
        self._role_combo.setEnabled(False)
        role_row.addWidget(QLabel("角色："))
        role_row.addWidget(self._role_combo)
        role_row.addStretch(1)
        account_form.addRow(role_row)

        self._login_btn = QPushButton("登录（未实现）")
        self._login_btn.setEnabled(False)
        self._login_btn.setToolTip(
            "账户系统属 P7，尚未实现。此处不模拟登录成功状态。"
        )
        account_form.addRow(self._login_btn)
        if accounts is not None:
            self._username_edit.setEnabled(True); self._password_edit.setEnabled(True)
            self._username_edit.setPlaceholderText("首次使用设置管理员用户名")
            self._password_edit.setPlaceholderText("至少 10 个字符，不保存明文")
            self._login_btn.clicked.connect(self._on_login)
            self._logout_btn=QPushButton("退出登录")
            self._logout_btn.clicked.connect(self._on_logout)
            self._member_btn=QPushButton("用上方用户名和口令创建成员")
            self._member_btn.clicked.connect(self._on_create_member)
            account_form.addRow(self._logout_btn);account_form.addRow(self._member_btn)
        layout.addWidget(account_group)

        # ---- 隐私开关 ----
        privacy_group = QGroupBox("隐私与录制控制")
        privacy_form = QFormLayout(privacy_group)
        self._research_check = QCheckBox("科研模式")
        self._authorized_check = QCheckBox("已获得录制授权")
        self._audio_check = QCheckBox("允许持久化音频")
        self._video_check = QCheckBox("允许持久化视频")
        self._imu_check = QCheckBox("允许持久化 IMU 数据")
        self._mask_check = QCheckBox("视频中人脸打码（预留）")
        self._mask_check.setEnabled(False)
        self._mask_check.setToolTip("尚未实现，不代表录制视频已匿名化")
        for widget in (
            self._research_check,
            self._authorized_check,
            self._audio_check,
            self._video_check,
            self._imu_check,
            self._mask_check,
        ):
            privacy_form.addRow(widget)

        self._retain_spin = QComboBox()
        self._retain_spin.addItems(["7 天", "30 天", "90 天", "永久（不推荐）"])
        self._retain_spin.setCurrentIndex(1)
        self._retain_spin.setToolTip("仅保存管理偏好，不会自动删除实验原始数据")
        privacy_form.addRow("原始数据保留期：", self._retain_spin)

        self._notes_edit = QPlainTextEdit()
        self._notes_edit.setPlaceholderText("备注（参与者编号、场地条件等）")
        self._notes_edit.setFixedHeight(60)
        privacy_form.addRow("备注：", self._notes_edit)
        layout.addWidget(privacy_group)

        # ---- 权限说明 ----
        self._permission_view = QPlainTextEdit()
        self._permission_view.setReadOnly(True)
        self._permission_view.setFixedHeight(120)
        self._permission_view.setPlainText(self._permission_summary())
        layout.addWidget(self._permission_view)

        # ---- 操作 ----
        button_row = QHBoxLayout()
        save_btn = QPushButton("保存隐私设置")
        save_btn.clicked.connect(self._on_save)
        load_btn = QPushButton("重新载入")
        load_btn.clicked.connect(self._on_load)
        button_row.addWidget(save_btn)
        button_row.addWidget(load_btn)
        button_row.addStretch(1)
        layout.addLayout(button_row)

        self._load_into_widgets()
        if self._accounts is not None:
            self._refresh_account()

    def _refresh_account(self):
        user=self._accounts.current_user()
        self._account_label.setText(f"{user.username}（{user.role.value}）" if user else "未登录")
        self._login_btn.setEnabled(user is None)
        self._login_btn.setText("登录" if self._accounts.store.has_admin() else "创建首个管理员并登录")
        self._logout_btn.setEnabled(user is not None)
        self._member_btn.setEnabled(user is not None and user.role.value=="admin")
        self._permission_view.setPlainText(self._permission_summary())

    def _on_login(self):
        try:
            self.account_changed.emit(None)
            username=self._username_edit.text();password=self._password_edit.text()
            if not self._accounts.store.has_admin():
                self._accounts.initialize_admin(username,password)
            if not self._accounts.login(username,password):
                raise ValueError("用户名或口令不正确")
            self._refresh_account();self.account_changed.emit(self._accounts.current_user())
        except Exception as exc:
            self._account_label.setText(str(exc))
        finally:
            self._password_edit.clear()

    def _on_logout(self):
        self._accounts.logout();self._refresh_account();self.account_changed.emit(None)

    def _on_create_member(self):
        try:
            member=self._accounts.create_member(self._username_edit.text(),self._password_edit.text())
            self._account_label.setText(f"已创建成员 {member.username}")
        except Exception as exc:
            self._account_label.setText(str(exc))
        finally:
            self._password_edit.clear()

    # ---- 内部 ----

    def _load_into_widgets(self) -> None:
        self._research_check.setChecked(self._settings.research_mode)
        self._authorized_check.setChecked(self._settings.recording_authorized)
        self._audio_check.setChecked(self._settings.allow_audio_persistence)
        self._video_check.setChecked(self._settings.allow_video_persistence)
        self._imu_check.setChecked(self._settings.allow_imu_persistence)
        self._mask_check.setChecked(self._settings.mask_face_in_video)
        self._notes_edit.setPlainText(self._settings.notes)
        index = {"7 天": 7, "30 天": 30, "90 天": 90}.get(
            self._retain_spin.currentText(), 30
        )
        self._retain_spin.setCurrentIndex(
            self._retain_spin.findText(f"{index} 天") if index != 30 else 1
        )

    def _collect(self) -> PrivacySettings:
        retain_map = {"7 天": 7, "30 天": 30, "90 天": 90, "永久（不推荐）": 0}
        return PrivacySettings(
            research_mode=self._research_check.isChecked(),
            recording_authorized=self._authorized_check.isChecked(),
            allow_audio_persistence=self._audio_check.isChecked(),
            allow_video_persistence=self._video_check.isChecked(),
            allow_imu_persistence=self._imu_check.isChecked(),
            mask_face_in_video=self._mask_check.isChecked(),
            retain_days=retain_map.get(self._retain_spin.currentText(), 30),
            notes=self._notes_edit.toPlainText(),
        )

    def _permission_summary(self) -> str:
        lines = ["当前权限判定：" if self._accounts else "当前权限判定（账户系统未实现，以下全部为拒绝）："]
        for action in (
            "开始录制原始音频",
            "开始录制原始视频",
            "导出实验原始数据",
            "删除实验目录",
            "修改参与者授权状态",
        ):
            icon="✓" if self._gate.can(action) else "❌"
            lines.append(f"  - {action}：{icon} {self._gate.reason(action)}")
        lines.append("")
        if self._accounts is not None:
            lines.append("成员只能访问自己或管理员明确共享的实验；共享原始数据须单独授权。")
            return "\n".join(lines)
        lines.append(
            "说明：以上是**真实状态**，不是占位符。"
            "P7 接入账户系统后，此处由 PermissionGate 统一给出结果。"
        )
        return "\n".join(lines)

    def _on_save(self) -> None:
        self._settings = self._collect()
        if self._path is not None:
            self._settings.save(self._path)
        self.settings_changed.emit(self._settings)

    def _on_load(self) -> None:
        if self._path is not None and self._path.exists():
            self._settings = PrivacySettings.load(self._path)
        self._load_into_widgets()

    # ---- 测试辅助 ----

    @property
    def settings(self) -> PrivacySettings:
        return self._settings

    @property
    def account_text(self) -> str:
        return self._account_label.text()

    @property
    def permission_text(self) -> str:
        return self._permission_view.toPlainText()
