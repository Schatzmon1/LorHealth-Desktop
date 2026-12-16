"""Keyboard help — rendered from the binding registry, never written by hand.

The footer is the honest part: if a key is not in this list it is not bound,
so the sheet cannot promise a shortcut that does nothing.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from . import shortcuts as SC
from .palette import DimOverlay
from .shell import label, rule_line
from .theme import S1, S2, S3, S4, S5, Theme

#: screens that exist in the data model but not yet as UI, with the slice that
#: will build them — shown so an empty nav item is explained rather than hidden
NOT_BUILT: list[tuple[str, str]] = []


#: the everyday jobs, in the words a person would use to ask
HOW_TO: list[tuple[str, str]] = [
    ("Log a meal",
     "Press “Log food or drink” and type what you had, like “2 eggs and toast "
     "for breakfast”. A food the app has not seen can be added right there."),
    ("Add a medication",
     "Open Medications and fill in “Add a medication”. Its doses then appear "
     "on My day, where one click marks them taken."),
    ("Track periods and cycle symptoms",
     "Open Reproductive health and turn it on. It stays out of reports unless "
     "you tick it on the Reports screen."),
    ("Record weight, blood pressure or a lab result",
     "Open Readings & documents and use “Add a reading”."),
    ("Look at another day",
     "On My day, use the arrows next to Today."),
    ("Fix a mistake",
     "Right after saving, press Undo at the bottom. Later, open Timeline, "
     "pick the meal and choose “Edit this meal”."),
    ("Make a summary for my doctor",
     "Open Reports, tick what to include and press Export PDF."),
]


class HelpSheet(DimOverlay):
    dismissed = Signal()

    def __init__(self, theme: Theme, parent: QWidget):
        super().__init__(theme, parent, top=80)
        panel = QFrame(parent)
        panel.setObjectName("card")
        panel.setFixedWidth(640)
        panel.setStyleSheet(
            f"QFrame#card {{ background:{theme.panel}; border:1px solid {theme.rule};"
            f" border-radius:{theme.radius + 2}px; }}"
            f" QLabel {{ background:transparent; }}")
        self.panel = panel
        col = QVBoxLayout(panel)
        col.setContentsMargins(S5, S4, S5, S5)
        col.setSpacing(S1)

        head = QHBoxLayout()
        title = QLabel("Help")
        title.setStyleSheet(f"color:{theme.ink}; font-size:{theme.t_section}px;"
                            f" font-weight:bold;")
        head.addWidget(title)
        head.addStretch(1)
        close = QPushButton("Close  Esc")
        close.setObjectName("tiny")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(self.dismiss)
        head.addWidget(close)
        col.addLayout(head)
        col.addSpacing(S1)

        for keys, what in SC.rows():
            row = QHBoxLayout()
            row.setSpacing(S3)
            chip = QLabel(keys)
            chip.setFixedWidth(84)
            chip.setAlignment(Qt.AlignCenter)
            chip.setStyleSheet(
                f"color:{theme.ink}; border:1px solid {theme.rule};"
                f" border-radius:{theme.radius_s}px;"
                f" background:{theme.panel_alt}; padding:3px 0;"
                f" font-size:{theme.t_chip}px; font-weight:bold;")
            row.addWidget(chip)
            desc = label(what, theme, "meta")
            row.addWidget(desc)
            row.addStretch(1)
            col.addLayout(row)

        col.addSpacing(S3)
        col.addWidget(rule_line(theme))
        col.addSpacing(S2)
        how = QLabel("How do I…")
        how.setStyleSheet(f"color:{theme.ink}; font-size:{theme.t_section}px;"
                          f" font-weight:600;")
        col.addWidget(how)
        for question, answer in HOW_TO:
            q = label(question, theme, "meta")
            q.setStyleSheet(f"color:{theme.ink}; font-weight:600;")
            q.setContentsMargins(0, S1, 0, 0)
            col.addWidget(q)
            col.addWidget(label(answer, theme, "meta", wrap=True))

        self.col.addWidget(panel, 0, Qt.AlignHCenter | Qt.AlignTop)
        self.col.addStretch(1)

    def dismiss(self):
        self.dismissed.emit()
        super().dismiss()
