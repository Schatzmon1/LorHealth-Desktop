"""Idle lock: a real timer, a visible countdown, and an honest curtain.

This is casual-access protection, not authentication. With no password set, the
curtain says so — pretending otherwise would be the same kind of lie as a
hard-coded "Locked in 14:32" label.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from .theme import S3, S4, S5, Theme

DEFAULT_MINUTES = 15


def mmss(total: int) -> str:
    total = max(0, total)
    return f"{total // 60:02d}:{total % 60:02d}"


class LockCurtain(QFrame):
    unlock_requested = Signal()

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setObjectName("curtain")
        self.setStyleSheet(
            f"#curtain {{ background:{theme.bg}; border:0; }}"
            f"#curtain QLabel {{ background:transparent; }}")
        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S5, S5, S5)
        col.setSpacing(S3)
        col.addStretch(1)

        title = QLabel("Screen locked")
        title.setStyleSheet(
            f"color:{theme.ink}; font-size:24px; font-weight:bold;")
        title.setAlignment(Qt.AlignCenter)
        col.addWidget(title)

        sub = QLabel("Your records are hidden until you unlock.")
        sub.setStyleSheet(f"color:{theme.ink2}; font-size:13px;")
        sub.setAlignment(Qt.AlignCenter)
        sub.setWordWrap(True)
        col.addWidget(sub)

        warn = QLabel("There is no password yet, so this only keeps your records "
                      "away from a passing glance.")
        warn.setStyleSheet(f"color:{theme.ink3}; font-size:13px;")
        warn.setWordWrap(True)
        warn.setAlignment(Qt.AlignCenter)
        col.addWidget(warn)

        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("Unlock")
        btn.setStyleSheet(
            f"QPushButton {{ background:{theme.accent}; color:{theme.on_accent};"
            f" border:0; border-radius:{theme.radius_s}px;"
            f" padding:10px 28px; font-size:14px; font-weight:600; }}"
            f"QPushButton:hover {{ background:{theme.accent_hover}; }}")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self.unlock_requested.emit)
        row.addWidget(btn)
        row.addStretch(1)
        col.addLayout(row)
        col.addStretch(1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.parentWidget():
            self.setGeometry(self.parentWidget().rect())


class IdleLock(QObject):
    """Counts down real idle seconds and locks the window when they run out."""

    def __init__(self, window: QWidget, theme: Theme, minutes: int = DEFAULT_MINUTES):
        super().__init__(window)
        self.window = window
        self.theme = theme
        self.total = minutes * 60
        self.remaining = self.total
        self.locked = False
        self.curtain: LockCurtain | None = None

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

        QApplication.instance().installEventFilter(self)
        self.publish()

    # -- filtering ------------------------------------------------------
    def eventFilter(self, obj, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress,
                            QEvent.Wheel, QEvent.MouseMove):
            if not self.locked:
                self.remaining = self.total
                self.publish()
        return False

    def _tick(self):
        if self.locked:
            return
        self.remaining = max(0, self.remaining - 1)
        self.publish()
        if self.remaining == 0:
            self.lock()

    def publish(self):
        rail = getattr(self.window, "rail", None)
        if rail is not None and hasattr(rail, "set_lock_text"):
            label = ("locked" if self.locked
                     else f"Locks in {mmss(self.remaining)}")
            rail.set_lock_text(label, warn=self.remaining <= 60)

    # -- locking --------------------------------------------------------
    def lock(self):
        if self.locked:
            return
        self.locked = True
        self.publish()
        self.curtain = LockCurtain(self.theme, self.window)
        self.curtain.unlock_requested.connect(self.unlock)
        self.curtain.setGeometry(self.window.rect())
        self.curtain.show()
        self.curtain.raise_()

    def unlock(self):
        if self.curtain is not None:
            self.curtain.hide()
            self.curtain.deleteLater()
            self.curtain = None
        self.locked = False
        self.remaining = self.total
        self.publish()
