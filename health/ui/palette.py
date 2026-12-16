"""Screen 3b — the '/' palette: search every record, or run a command.

Keyboard is the primary input (↑ ↓ ⏎), mouse the fallback. Results are rows in
a layout rather than a QListWidget so the badge/title/detail structure and the
selection rule match the rest of the app instead of the platform's item style.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QScrollArea, QVBoxLayout, QWidget)

from ..services import search as S
from .shell import label
from .theme import S1, S2, S3, S4, S5, Theme


@dataclass
class Command:
    label: str
    detail: str
    run: Callable[[], None]


class DimOverlay(QFrame):
    """Dimmed backdrop; the child sets .panel and calls dismiss()."""

    def __init__(self, theme: Theme, parent: QWidget, top: int = 72):
        super().__init__(parent)
        self.theme = theme
        self.setAttribute(Qt.WA_StyledBackground, True)
        tint = "rgba(18,24,31,0.20)" if theme.name == "light" else "rgba(0,0,0,0.45)"
        self.setObjectName("dim")
        self.setStyleSheet(f"QFrame#dim {{ background:{tint}; border:0; }}")
        self.setGeometry(parent.rect())
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(0, top, 0, 0)
        self.col.setSpacing(0)
        self.panel: QWidget | None = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.parentWidget():
            self.setGeometry(self.parentWidget().rect())

    def mousePressEvent(self, event):
        if self.panel is not None and not self.panel.geometry().contains(
                event.position().toPoint()):
            self.dismiss()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(event)

    def dismiss(self):
        self.hide()
        self.deleteLater()


class Row(QFrame):
    """One result: badge · title · where it lives."""

    def __init__(self, theme: Theme, badge: str, title: str, right: str,
                 on_activate: Callable[[], None]):
        super().__init__()
        self.theme = theme
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(38)
        row = QHBoxLayout(self)
        row.setContentsMargins(S3, 0, S3, 0)
        row.setSpacing(S3)

        tag = QLabel(badge)
        tag.setFixedWidth(66)
        f = tag.font()
        f.setPixelSize(theme.t_chip)
        f.setWeight(QFont.Bold)
        tag.setFont(f)
        row.addWidget(tag)
        self.tag = tag

        lb = QLabel(title)
        lb.setStyleSheet(f"color:{theme.ink}; font-size:{theme.t_base}px;")
        f = lb.font()
        f.setWeight(QFont.DemiBold)
        lb.setFont(f)
        row.addWidget(lb, 1)
        self.name = lb

        where = QLabel(right)
        where.setStyleSheet(f"color:{theme.ink3}; font-size:{theme.t_chip}px;")
        row.addWidget(where)
        self.where = where

        self._on_activate = on_activate
        self.set_selected(False)

    def set_selected(self, on: bool):
        t = self.theme
        if on:
            self.setStyleSheet(
                f"QFrame {{ background:{t.accent_soft};"
                f" border-left:3px solid {t.accent}; border-top:0; border-right:0;"
                f" border-bottom:1px solid {t.rule2}; }}")
            self.tag.setStyleSheet(f"color:{t.accent}; font-weight:bold;")
        else:
            self.setStyleSheet(
                f"QFrame {{ background:{t.panel}; border-left:3px solid {t.panel};"
                f" border-top:0; border-right:0;"
                f" border-bottom:1px solid {t.rule2}; }}")
            self.tag.setStyleSheet(f"color:{t.ink3}; font-weight:bold;")

    def mousePressEvent(self, event):
        self._on_activate()


class SearchPalette(DimOverlay):
    """Live search over the database, plus a short command list."""

    dismissed = Signal()

    def __init__(self, theme: Theme, parent: QWidget, con, commands: list[Command],
                 on_pick: Callable[[object], None]):
        super().__init__(theme, parent, top=96)
        self.con = con
        self.commands = commands
        self.on_pick = on_pick
        self.rows: list[Row] = []
        self._sel = 0
        self._targets: list[object] = []

        panel = QFrame(parent)
        panel.setObjectName("card")
        panel.setFixedWidth(720)
        panel.setStyleSheet(
            f"QFrame#card {{ background:{theme.panel}; border:1px solid {theme.ink2}; }}"
            f" QLabel {{ background:transparent; }}")
        self.panel = panel
        shell = QVBoxLayout(panel)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(S3, S2, S3, S2)
        head.setSpacing(S2)
        self.input = QLineEdit()
        self.input.setPlaceholderText(
            "Search meals, doses, symptoms, labs, foods — or pick a command")
        self.input.setStyleSheet(
            f"QLineEdit {{ border:0; background:transparent; color:{theme.ink};"
            f" font-size:{theme.t_base}px; padding:6px 0; }}")
        self.input.textChanged.connect(self._rebuild)
        self.input.installEventFilter(self)
        head.addWidget(self.input, 1)
        count = label("", theme, "tiny")
        head.addWidget(count)
        self.count = count
        shell.addLayout(head)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{theme.rule};")
        shell.addWidget(line)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMaximumHeight(360)
        self.scroll.setStyleSheet("QScrollArea { border:0; }")
        body = QWidget()
        self.list_col = QVBoxLayout(body)
        self.list_col.setContentsMargins(0, 0, 0, 0)
        self.list_col.setSpacing(0)
        self.list_col.addStretch(1)
        self.scroll.setWidget(body)
        shell.addWidget(self.scroll)

        foot = QFrame()
        foot.setFixedHeight(26)
        foot.setStyleSheet(f"background:{theme.panel_alt}; border-top:1px solid {theme.rule2};")
        frow = QHBoxLayout(foot)
        frow.setContentsMargins(S3, 0, S3, 0)
        self.foot = label("", theme, "tiny")
        frow.addWidget(self.foot)
        frow.addStretch(1)
        frow.addWidget(label("↑↓ move  ·  ⏎ open  ·  Esc close", theme, "tiny"))
        shell.addWidget(foot)

        self.col.addWidget(panel, 0, Qt.AlignHCenter | Qt.AlignTop)
        self.col.addStretch(1)
        self._rebuild("")
        self.input.setFocus()

    # -- building -------------------------------------------------------
    def _clear(self):
        for row in self.rows:
            self.list_col.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        self._targets = []

    def _add(self, badge: str, title: str, right: str, target) -> None:
        row = Row(self.theme, badge, title, right,
                  lambda t=target: self._activate(t))
        row.name.setText(QFontMetrics(row.name.font()).elidedText(
            title, Qt.ElideRight, 380))
        self.list_col.insertWidget(len(self.rows), row)
        self.rows.append(row)
        self._targets.append(target)

    def _rebuild(self, text: str):
        self._clear()
        q = (text or "").strip()
        if q:
            # commands are searchable by name too — typing "edit" must find
            # "Edit last meal", or the palette is records-only by accident
            needle = q.lower()
            for cmd in self.commands:
                if needle in cmd.label.lower() or needle in cmd.detail.lower():
                    self._add("GO", cmd.label, cmd.detail, cmd)
            for hit in S.search(self.con, q, limit=max(0, 9 - len(self.rows))):
                self._add(hit.badge, hit.title, hit.right, hit)
            self.foot.setText(
                "results from your records and the food library"
                if self.rows else "no match — nothing is created by searching")
        else:
            for cmd in self.commands:
                self._add("GO", cmd.label, cmd.detail, cmd)
            self.foot.setText("commands · type to search instead")
        self.count.setText(f"{len(self.rows)}" if self.rows else "")
        self._sel = 0
        self._paint_selection()

    def _paint_selection(self):
        for i, row in enumerate(self.rows):
            row.set_selected(i == self._sel)

    # -- interaction ----------------------------------------------------
    def eventFilter(self, obj, event):
        if obj is self.input and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up):
                if self.rows:
                    step = 1 if key == Qt.Key_Down else -1
                    self._sel = (self._sel + step) % len(self.rows)
                    self._paint_selection()
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._activate(self._targets[self._sel]) if self.rows else None
                return True
            if key == Qt.Key_Escape:
                self.dismiss()
                return True
        return super().eventFilter(obj, event)

    def _activate(self, target):
        self.dismiss()
        self.on_pick(target)

    def dismiss(self):
        self.dismissed.emit()
        super().dismiss()


class HitRow(QFrame):
    """Kept for callers that want a bare row; same visuals as Row."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.setFixedHeight(38)
