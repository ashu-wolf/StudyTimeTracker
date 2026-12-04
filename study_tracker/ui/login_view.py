"""Login, account registration, and offline password reset view."""

from __future__ import annotations

from datetime import datetime, tzinfo

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from study_tracker.services.auth import AuthError, AuthService, LoginResult


_REASON_LABELS = {
    "idle": "Inactivity (idle timeout)",
    "lock": "Windows screen locked / signed out",
    "sleep": "PC went to sleep / hibernate",
    "shutdown": "Windows shutdown / sign-out",
    "recovered": "Unexpected shutdown or crash (recovered at last heartbeat)",
}


class LoginView(QWidget):
    """Manual login, new-account creation, and offline password reset panel."""

    logged_in = Signal(object)  # emits LoginResult

    def __init__(self, auth: AuthService, local_tz: tzinfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._auth = auth
        self._local_tz = local_tz
        self.setObjectName("loginPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "#loginPage { background: #000000; }"
            "#authCard { background: #111827; border: 1px solid #2d3748; border-radius: 12px; }"
            "#authCard QLabel { color: #e2e8f0; }"
            "#authCard QLineEdit { background: #1f2937; color: #f8fafc; border: 1px solid #4b5563; border-radius: 6px; padding: 6px; }"
            "#authCard QLineEdit:focus { border: 1px solid #38bdf8; }"
        )

        outer = QVBoxLayout(self)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("authCard")
        card.setFixedWidth(470)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(28, 28, 28, 28)
        card_layout.setSpacing(14)

        title = QLabel("Study Time Tracker")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #ffffff;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(title)

        subtitle = QLabel("Sign in manually to track your offline study sessions.")
        subtitle.setStyleSheet("color: #94a3b8; font-size: 13px;")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setWordWrap(True)
        card_layout.addWidget(subtitle)

        self._notice_banner = QLabel()
        self._notice_banner.setWordWrap(True)
        self._notice_banner.setVisible(False)
        self._notice_banner.setStyleSheet(
            "background: #422006; border: 1px solid #d97706; color: #fde68a; "
            "padding: 10px; border-radius: 6px; font-size: 12px;"
        )
        card_layout.addWidget(self._notice_banner)

        self._error_label = QLabel()
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        self._error_label.setStyleSheet(
            "background: #450a0a; border: 1px solid #dc2626; color: #fecaca; "
            "padding: 8px; border-radius: 6px; font-size: 12px;"
        )
        card_layout.addWidget(self._error_label)

        # Mode switch buttons
        tab_row = QHBoxLayout()
        self._login_tab_btn = QPushButton("Sign In")
        self._register_tab_btn = QPushButton("Create Account")
        self._reset_tab_btn = QPushButton("Reset Password")
        for btn in (self._login_tab_btn, self._register_tab_btn, self._reset_tab_btn):
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._login_tab_btn.setChecked(True)
        self._login_tab_btn.clicked.connect(lambda: self._switch_mode(0))
        self._register_tab_btn.clicked.connect(lambda: self._switch_mode(1))
        self._reset_tab_btn.clicked.connect(lambda: self._switch_mode(2))
        tab_row.addWidget(self._login_tab_btn)
        tab_row.addWidget(self._register_tab_btn)
        tab_row.addWidget(self._reset_tab_btn)
        card_layout.addLayout(tab_row)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_login_form())
        self._stack.addWidget(self._build_register_form())
        self._stack.addWidget(self._build_reset_form())
        card_layout.addWidget(self._stack)

        outer.addWidget(card)
        self._update_tab_styles()

    def _build_login_form(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(10)

        self._login_user = QLineEdit()
        self._login_user.setPlaceholderText("Username")
        self._login_pass = QLineEdit()
        self._login_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._login_pass.setPlaceholderText("Password")
        self._login_pass.returnPressed.connect(self._handle_login)

        form.addRow("Username", self._login_user)
        form.addRow("Password", self._login_pass)
        layout.addLayout(form)

        submit = QPushButton("Login")
        submit.setDefault(True)
        submit.setCursor(Qt.CursorShape.PointingHandCursor)
        submit.setStyleSheet(
            "background: #2563eb; color: white; font-weight: 600; padding: 9px; border-radius: 6px;"
        )
        submit.clicked.connect(self._handle_login)
        layout.addWidget(submit)

        forgot_btn = QPushButton("Forgot password? Reset it here")
        forgot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        forgot_btn.setStyleSheet(
            "background: transparent; border: none; color: #38bdf8; font-size: 12px; padding: 2px;"
        )
        forgot_btn.clicked.connect(self._open_reset_from_login)
        layout.addWidget(forgot_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        return w

    def _build_register_form(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(10)

        self._reg_user = QLineEdit()
        self._reg_user.setPlaceholderText("3-40 chars (letters, digits, _ . -)")
        self._reg_pass = QLineEdit()
        self._reg_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._reg_pass.setPlaceholderText("Minimum 8 characters")
        self._reg_confirm = QLineEdit()
        self._reg_confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self._reg_confirm.setPlaceholderText("Re-enter password")
        self._reg_recovery = QLineEdit()
        self._reg_recovery.setEchoMode(QLineEdit.EchoMode.Password)
        self._reg_recovery.setPlaceholderText("Optional key to protect password reset")
        self._reg_recovery.returnPressed.connect(self._handle_register)

        form.addRow("Username", self._reg_user)
        form.addRow("Password", self._reg_pass)
        form.addRow("Confirm", self._reg_confirm)
        form.addRow("Recovery Key", self._reg_recovery)
        layout.addLayout(form)

        submit = QPushButton("Create Account")
        submit.setCursor(Qt.CursorShape.PointingHandCursor)
        submit.setStyleSheet(
            "background: #15803d; color: white; font-weight: 600; padding: 9px; border-radius: 6px;"
        )
        submit.clicked.connect(self._handle_register)
        layout.addWidget(submit)
        return w

    def _build_reset_form(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(10)

        self._reset_user = QLineEdit()
        self._reset_user.setPlaceholderText("Existing username")
        self._reset_recovery = QLineEdit()
        self._reset_recovery.setEchoMode(QLineEdit.EchoMode.Password)
        self._reset_recovery.setPlaceholderText("Leave blank if no recovery key was set")
        self._reset_new_pass = QLineEdit()
        self._reset_new_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._reset_new_pass.setPlaceholderText("Minimum 8 characters")
        self._reset_confirm_pass = QLineEdit()
        self._reset_confirm_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._reset_confirm_pass.setPlaceholderText("Re-enter new password")
        self._reset_confirm_pass.returnPressed.connect(self._handle_reset_password)

        form.addRow("Username", self._reset_user)
        form.addRow("Recovery Key", self._reset_recovery)
        form.addRow("New Password", self._reset_new_pass)
        form.addRow("Confirm", self._reset_confirm_pass)
        layout.addLayout(form)

        submit = QPushButton("Reset Password")
        submit.setCursor(Qt.CursorShape.PointingHandCursor)
        submit.setStyleSheet(
            "background: #d97706; color: white; font-weight: 600; padding: 9px; border-radius: 6px;"
        )
        submit.clicked.connect(self._handle_reset_password)
        layout.addWidget(submit)
        return w

    def _open_reset_from_login(self) -> None:
        username = self._login_user.text().strip()
        if username and not self._reset_user.text().strip():
            self._reset_user.setText(username)
        self._switch_mode(2)

    def _switch_mode(self, idx: int) -> None:
        self._stack.setCurrentIndex(idx)
        self._login_tab_btn.setChecked(idx == 0)
        self._register_tab_btn.setChecked(idx == 1)
        self._reset_tab_btn.setChecked(idx == 2)
        self._error_label.setVisible(False)
        self._update_tab_styles()

    def _update_tab_styles(self) -> None:
        active = "background: #2563eb; color: #ffffff; font-weight: 600; padding: 6px; border-radius: 6px;"
        inactive = "background: #1f2937; color: #cbd5e1; padding: 6px; border-radius: 6px;"
        self._login_tab_btn.setStyleSheet(active if self._stack.currentIndex() == 0 else inactive)
        self._register_tab_btn.setStyleSheet(active if self._stack.currentIndex() == 1 else inactive)
        self._reset_tab_btn.setStyleSheet(active if self._stack.currentIndex() == 2 else inactive)

    def show_timeout_notice(self, reason: str, ended_at_utc: datetime) -> None:
        local_dt = ended_at_utc.astimezone(self._local_tz)
        reason_text = _REASON_LABELS.get(reason, reason)
        self._notice_banner.setText(
            f"Previous session ended automatically ({reason_text}) at {local_dt.strftime('%Y-%m-%d %H:%M:%S')}."
        )
        self._notice_banner.setVisible(True)

    def clear_fields(self) -> None:
        self._login_pass.clear()
        self._reg_pass.clear()
        self._reg_confirm.clear()
        self._reg_recovery.clear()
        self._reset_recovery.clear()
        self._reset_new_pass.clear()
        self._reset_confirm_pass.clear()
        self._error_label.setVisible(False)

    def _handle_login(self) -> None:
        self._error_label.setVisible(False)
        try:
            result: LoginResult = self._auth.login(
                self._login_user.text(),
                self._login_pass.text(),
            )
        except AuthError as exc:
            self._error_label.setText(str(exc))
            self._error_label.setVisible(True)
            return

        self._login_pass.clear()
        self._notice_banner.setVisible(False)
        self.logged_in.emit(result)

    def _handle_register(self) -> None:
        self._error_label.setVisible(False)
        username = self._reg_user.text().strip()
        try:
            self._auth.register(
                username,
                self._reg_pass.text(),
                self._reg_confirm.text(),
                recovery_key=self._reg_recovery.text() or None,
            )
        except AuthError as exc:
            self._error_label.setText(str(exc))
            self._error_label.setVisible(True)
            return

        self._reg_pass.clear()
        self._reg_confirm.clear()
        self._reg_recovery.clear()
        self._login_user.setText(username)
        self._switch_mode(0)
        self._notice_banner.setText(f"Account '{username}' created. Please sign in manually.")
        self._notice_banner.setVisible(True)

    def _handle_reset_password(self) -> None:
        self._error_label.setVisible(False)
        username = self._reset_user.text().strip()
        try:
            self._auth.reset_password(
                username,
                self._reset_new_pass.text(),
                self._reset_confirm_pass.text(),
                recovery_key=self._reset_recovery.text() or None,
            )
        except AuthError as exc:
            self._error_label.setText(str(exc))
            self._error_label.setVisible(True)
            return

        self._reset_recovery.clear()
        self._reset_new_pass.clear()
        self._reset_confirm_pass.clear()
        self._login_user.setText(username)
        self._switch_mode(0)
        self._notice_banner.setText(f"Password reset for '{username}'. Please sign in with your new password.")
        self._notice_banner.setVisible(True)
