"""Provenance and status chips, shape-coded as specified in §9.

Each chip differs in border style, corner radius or fill, so the seven sources
survive greyscale, protanopia, deuteranopia, and dark mode. Text is always real
text: a colour-blind user, a screen reader and a printed report all need it.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .theme import Theme

# kind -> (label, shape)
#   shape: pill | square | dashed | double | device | filled | hatched | amber | reject | dotted
SOURCE_CHIPS = {
    "typed":  ("Typed", "pill"),
    "import": ("Import", "filled"),
    "ocr":    ("OCR", "dashed"),
    "ai":     ("AI proposal", "double"),
    "device": ("Device", "device"),
    "db":     ("DB", "filled"),
    "calc":   ("Calc", "hatched"),
}
STATUS_CHIPS = {
    "unverified": ("Unverified \u2020", "amber"),
    "rejected":   ("Rejected", "reject"),
    "estimate":   ("Estimate", "dotted"),
    "superseded": ("Superseded", "hatched"),
}

DESCRIPTIONS = {
    "typed": "Entered by you on this device",
    "import": "Read from a file or structured import",
    "ocr": "Extracted from a document, unconfirmed",
    "ai": "Proposed by a model, never confirmed",
    "device": "Reported by a wearable or measuring device",
    "db": "From a reference database (USDA FoodData Central)",
    "calc": "Calculated by this application from other values",
    "unverified": "Awaiting your review",
    "rejected": "Reviewed and refused; excluded from reports",
    "estimate": "Modelled, not measured",
    "superseded": "Replaced by a corrected record",
}


class Chip(QWidget):
    """A single chip. Fixed to its text so rows never reflow when it changes."""

    def __init__(self, kind: str, theme: Theme, parent=None):
        super().__init__(parent)
        label, shape = {**SOURCE_CHIPS, **STATUS_CHIPS}[kind]
        self.kind, self.label, self.shape, self.theme = kind, label, shape, theme
        f = QFont()
        f.setPixelSize(theme.t_chip)
        f.setBold(True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.4)
        self.setFont(f)
        fm = QFontMetrics(f)
        pad = 9 if shape in ("double", "device") else 7
        self._w = fm.horizontalAdvance(label.upper()) + pad * 2
        self._h = fm.height() + 4
        self.setFixedSize(self._w, self._h)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setToolTip(DESCRIPTIONS.get(kind, ""))

    def paintEvent(self, _event):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)

        ink, bg, rule = t.chip_ink, "transparent", t.chip_rule
        width = 1.0
        style = Qt.SolidLine

        if self.shape == "amber":
            ink, bg, rule = t.amber_ink, t.amber_bg, t.amber_rule
        elif self.shape == "reject":
            ink, rule = t.danger_ink, t.danger_ink
        elif self.shape == "dashed":
            style = Qt.DashLine
        elif self.shape == "dotted":
            style = Qt.DotLine
        elif self.shape == "double":
            width = 2.4
        elif self.shape == "device":
            p.fillRect(QRectF(r.left(), r.top(), 3.0, r.height()), QColor(rule))

        radius = 8.0 if self.shape == "pill" else 2.0
        if self.shape == "filled" and bg == "transparent":
            bg = t.chip_bg

        pen = QPen(QColor(rule))
        pen.setWidthF(width)
        pen.setStyle(style)
        p.setPen(pen)
        if bg != "transparent":
            p.setBrush(QBrush(QColor(bg)))
        else:
            p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, radius, radius)

        if self.shape == "hatched":
            p.save()
            p.setClipRect(r)
            hatch = QPen(QColor(rule))
            hatch.setWidthF(0.6)
            hatch.setColor(QColor(rule))
            p.setPen(hatch)
            step = 8
            x = r.left() - r.height()
            while x < r.right() + r.height():
                p.drawLine(int(x), int(r.bottom()), int(x + r.height()), int(r.top()))
                x += step
            p.restore()
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, radius, radius)

        p.setPen(QColor(ink))
        f = self.font()
        if self.shape == "reject":
            f.setStrikeOut(True)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, self.label.upper())
        p.end()


def chip_row(widgets, spacing=4):
    from PySide6.QtWidgets import QHBoxLayout

    box = QHBoxLayout()
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(spacing)
    for w in widgets:
        box.addWidget(w)
    box.addStretch(1)
    return box
