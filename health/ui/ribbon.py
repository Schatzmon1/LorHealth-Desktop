"""A day-by-day bar ribbon shared by Activity and Sleep.

The one rule: a day with no record is drawn as an absent slot, never as a
zero-height bar. Bars are what was recorded; dashes are what was not.
"""
from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .theme import Theme


class DayBars(QWidget):
    def __init__(self, theme: Theme, days: int = 21, unit: str = "", target=None):
        super().__init__()
        self.theme = theme
        self.days = days
        self.unit = unit
        self.target = target
        self.series: dict[str, float] = {}
        self.present: set[str] = set()
        self.end_date: date = date.today()
        self.setFixedHeight(70)
        self.setToolTip(
            "Bar height is the value recorded that day. A dashed slot means "
            "nothing was recorded — it is not a zero.")

    def set_window(self, end_date: date, rows, key: str) -> None:
        self.end_date = end_date
        self.series = {}
        self.present = set()
        for r in rows:
            day = r["local_date"] if "local_date" in r.keys() else r["wake_date"]
            self.present.add(day)
            val = r[key]
            if val is not None:
                self.series[day] = float(val)
        self.update()

    def paintEvent(self, _event):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        base = h - 20
        top = 8
        span = base - top
        gap = 3
        n = self.days
        bw = max(4.0, (w - gap * (n - 1)) / n)
        peak = max([self.series.get((self.end_date - timedelta(days=n - 1 - i)).isoformat(), 0)
                    for i in range(n)] + [self.target or 0] + [1])
        for i in range(n):
            day = self.end_date - timedelta(days=n - 1 - i)
            key = day.isoformat()
            x = i * (bw + gap)
            if key in self.series:
                frac = self.series[key] / peak
                height = max(2.0, span * frac)
                p.fillRect(QRectF(x, base - height, bw, height), QColor(t.accent))
            elif key in self.present:
                p.fillRect(QRectF(x, base - 2, bw, 2), QColor(t.accent))
            else:
                p.setPen(QPen(QColor(t.rule), 1, Qt.DashLine))
                p.drawLine(int(x), int(base - 1), int(x + bw), int(base - 1))
        if self.target:
            y = base - span * (self.target / peak)
            p.setPen(QPen(QColor(t.ink3), 1, Qt.DashLine))
            p.drawLine(0, int(y), int(w), int(y))
        p.setPen(QColor(t.ink3))
        f = p.font()
        f.setPixelSize(t.t_chip)
        p.setFont(f)
        p.drawText(0, h - 4, f"{n} days ago")
        p.drawText(QRectF(w - 100, h - 16, 100, 14), int(Qt.AlignRight), "today")
        p.end()
