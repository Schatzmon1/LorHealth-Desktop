"""Key bindings — one registry, three consumers.

The help sheet, the status strip hint and the actual QShortcut objects are all
generated from BINDINGS. That is the point: a help sheet written by hand drifts
from the code the first time a binding changes, and then it lies. Here it cannot.

Single-key bindings ('/' and '?') are deliberately NOT QShortcuts: Qt hands a
plain key to a focused QLineEdit only if no shortcut claims it, so a '/' shortcut
would swallow the slash in "1/2 cup". They are handled by MainWindow.keyPressEvent,
which only sees keys the focused widget ignored — i.e. never while typing.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox,
                               QLineEdit, QPlainTextEdit, QTextEdit)

IS_MAC = sys.platform == "darwin"
MOD = "⌘" if IS_MAC else "Ctrl+"
MOD_KEY = Qt.META if IS_MAC else Qt.CTRL

#: widgets that own plain-character input; '/' and '?' must never be stolen
TYPING = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)


@dataclass(frozen=True)
class Binding:
    action: str
    keys: str            # what the user reads
    title: str           # what it does
    sequence: str | None  # QKeySequence string; None = single-key, filter-handled


BINDINGS: tuple[Binding, ...] = (
    Binding("quick_add", f"{MOD}K", "Log food or drink in plain words",
            "Ctrl+K"),
    Binding("search", "/", "Search everything you have recorded", None),
    Binding("lock", f"{MOD}L", "Lock the screen now", "Ctrl+L"),
    Binding("backup", f"{MOD}B", "Make a backup now", "Ctrl+B"),
    Binding("help", "?", "This list", None),
    Binding("dismiss", "Esc", "Close whatever is open", None),
)

_BY_ACTION = {b.action: b for b in BINDINGS}


def key_for(action: str) -> str:
    return _BY_ACTION[action].keys


def is_typing() -> bool:
    """True when the focused widget is entitled to plain characters."""
    fw = QApplication.focusWidget()
    return isinstance(fw, TYPING)


def install(win, handlers: dict) -> dict:
    """Create QShortcuts parented to the window; returns them by action name."""
    made: dict[str, QShortcut] = {}
    for binding in BINDINGS:
        if binding.sequence is None:
            continue
        handler = handlers.get(binding.action)
        if handler is None:
            continue
        sc = QShortcut(QKeySequence(binding.sequence), win)
        sc.setContext(Qt.WindowShortcut)
        sc.activated.connect(handler)
        made[binding.action] = sc
    return made


def hint() -> str:
    """Status-strip breadcrumb, derived so it cannot advertise a dead key."""
    return f"Press {key_for('help')} for help"


def rows() -> list[tuple[str, str]]:
    return [(b.keys, b.title) for b in BINDINGS]
