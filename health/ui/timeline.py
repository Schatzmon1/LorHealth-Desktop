"""Screen 1 — Timeline. One event stream, virtualised, with sticky day headers.

`QListView` + a delegate gives real virtualisation: only the rows in the viewport
are painted, whatever the row count. The test suite proves it by counting
delegate paint calls with 20k rows against 200 — the number stays the same, so
the cost is a function of the window, not the record.
"""
from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QListView,
                               QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout,
                               QWidget)

from ..services import timeline as T
from .shell import label, rule_line
from .theme import S1, S2, S3, S4, TYPE_ACCENT, Theme

ROW_H = 44
HEADER_H = 44          # uniform height is what makes 100k rows scroll smoothly



class TimelineModel(QAbstractListModel):
    def __init__(self, theme: Theme):
        super().__init__()
        self.theme = theme
        self.rows: list[T.Row] = []

    def set_rows(self, rows: list[T.Row]):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.DisplayRole:
            return f"{row.time} {row.title}" if row.kind == "event" else row.date
        if role == Qt.UserRole:
            return row
        return None

    def date_at(self, row: int) -> str:
        if not self.rows:
            return ""
        row = max(0, min(row, len(self.rows) - 1))
        return self.rows[row].date

    def next_event_row(self, row: int, step: int = 1) -> int | None:
        """Skip header rows so arrow keys land on real events only."""
        i = row + step
        while 0 <= i < len(self.rows):
            if self.rows[i].kind == "event":
                return i
            i += step
        return None


class TimelineDelegate(QStyledItemDelegate):
    """Paints one row. Counts its own calls so virtualisation is measurable."""

    def __init__(self, theme: Theme):
        super().__init__()
        self.theme = theme
        self.paints = 0

    def sizeHint(self, option, index):
        from PySide6.QtCore import QSize
        return QSize(0, ROW_H)

    def paint(self, painter: QPainter, option, index):
        self.paints += 1
        t = self.theme
        row: T.Row = index.data(Qt.UserRole)
        rect: QRect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)

        selected = bool(option.state & QStyle.State_Selected)
        bg = t.accent_soft if selected else t.panel
        painter.fillRect(rect, QColor(bg))

        if row.kind == "header":
            painter.fillRect(rect, QColor(t.fill))
            painter.setPen(QPen(QColor(t.rule), 1))
            painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
            f = QFont(painter.font())
            f.setPixelSize(t.t_base)
            f.setBold(True)
            painter.setFont(f)
            painter.setPen(QColor(t.ink))
            from datetime import date
            d = date.fromisoformat(row.date)
            painter.drawText(rect.adjusted(S4, 0, 0, 0),
                             Qt.AlignVCenter | Qt.AlignLeft,
                             d.strftime("%a %d %b %Y"))
            painter.setPen(QColor(t.ink3))
            f2 = QFont(painter.font())
            f2.setPixelSize(t.t_chip)
            f2.setBold(False)
            painter.setFont(f2)
            painter.drawText(rect.adjusted(0, 0, -(S4 + 14), 0),
                             Qt.AlignVCenter | Qt.AlignRight,
                             f"{row.count} entr{'ies' if row.count != 1 else 'y'}")
            painter.restore()
            return

        # left accent bar: shape-coded by domain, never colour alone
        accent = QColor(TYPE_ACCENT.get(row.event_type, t.ink3))
        painter.fillRect(QRect(rect.left() + S2, rect.top() + S2, 3, rect.height() - 2 * S2),
                         accent)

        f = QFont(painter.font())
        f.setPixelSize(t.t_chip)
        painter.setFont(f)
        painter.setPen(QColor(t.ink2))
        painter.drawText(QRect(rect.left() + S2 + S2 + 4, rect.top(), 52, rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, row.time)

        f = QFont(painter.font())
        f.setPixelSize(t.t_meta)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(t.ink))
        painter.drawText(QRect(rect.left() + 92, rect.top(), 160, rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft,
                         (f"{T.TYPES.get(row.event_type, row.event_type)} · {row.title}"
                          if row.title.lower() != row.event_type.lower()
                          else T.TYPES.get(row.event_type, row.event_type)))

        f = QFont(painter.font())
        f.setPixelSize(t.t_chip)
        f.setBold(False)
        painter.setFont(f)
        painter.setPen(QColor(t.ink3))
        painter.drawText(QRect(rect.left() + 258, rect.top(),
                               rect.width() - 400, rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft,
                         QFontMetrics(f).elidedText(row.detail, Qt.ElideRight,
                                                    max(40, rect.width() - 410)))

        # source marker as text, not just colour
        if row.verification and row.verification not in ("verified", "confirmed"):
            painter.setPen(QColor(t.amber_ink))
            painter.drawText(rect.adjusted(0, 0, -22, 0), Qt.AlignVCenter | Qt.AlignRight,
                             {"unverified": "Needs review",
                              "rejected": "Rejected"}.get(row.verification,
                                                          row.verification.title()))

        painter.setPen(QPen(QColor(t.rule2), 1))
        painter.drawLine(rect.left() + S4, rect.bottom(), rect.right() - S4, rect.bottom())
        painter.restore()


class TimelineList(QListView):
    """Sticky day header: the header of the day you are looking at stays on top."""

    def __init__(self, theme: Theme, model: TimelineModel):
        super().__init__()
        self.theme = theme
        self.setModel(model)
        self.setUniformItemSizes(True)          # the whole point
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet(
            f"QListView {{ border:0; background:{theme.panel}; outline:0; }}"
            f"QScrollBar:vertical {{ width:10px; background:{theme.bg}; }}"
            f"QScrollBar::handle:vertical {{ background:{theme.fill_strong};"
            f" min-height:28px; border-radius:0; }}"
            f"QScrollBar::add-line, QScrollBar::sub-line {{ height:0; }}")
        self.setItemDelegate(TimelineDelegate(theme))

    def sticky_date(self) -> str:
        idx = self.indexAt(QPoint(12, 2))
        if idx.isValid():
            return idx.model().date_at(idx.row())
        return self.model().date_at(0) if self.model().rowCount() else ""

    def paintEvent(self, event):
        super().paintEvent(event)
        text = self.sticky_date()
        if not text:
            return
        from datetime import date
        p = QPainter(self.viewport())
        h = 26
        p.fillRect(QRect(0, 0, self.viewport().width(), h), QColor(self.theme.fill))
        p.setPen(QPen(QColor(self.theme.rule), 1))
        p.drawLine(0, h - 1, self.viewport().width(), h - 1)
        f = QFont(p.font())
        f.setPixelSize(self.theme.t_chip)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(self.theme.ink))
        d = date.fromisoformat(text)
        p.drawText(QRect(S4, 0, 260, h), Qt.AlignVCenter | Qt.AlignLeft,
                   "▾ " + d.strftime("%A %d %B"))
        p.end()


class FilterBar(QWidget):
    changed = Signal()

    def __init__(self, theme: Theme, total: int):
        super().__init__()
        self.theme = theme
        self.kind = "all"
        self.days = 90
        row = QHBoxLayout(self)
        row.setContentsMargins(S4, S2, S4, S2)
        row.setSpacing(S1)
        self.buttons: dict[str, QPushButton] = {}
        for key, text, _types in T.FILTERS:
            b = QPushButton(text)
            b.setObjectName("tiny")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(key == "all")
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            row.addWidget(b)
            self.buttons[key] = b
        row.addSpacing(S3)
        row.addWidget(rule_line(theme))
        row.addSpacing(S3)
        self.range_buttons: dict[int, QPushButton] = {}
        for days, text in T.RANGES:
            b = QPushButton(text)
            b.setObjectName("tiny")
            b.setCheckable(True)
            b.setChecked(days == 90)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, d=days: self._pick_range(d))
            row.addWidget(b)
            self.range_buttons[days] = b
        row.addStretch(1)
        self.count = label(f"{total:,} events", theme, "tiny")
        row.addWidget(self.count)

    def _pick(self, key: str):
        self.kind = key
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        self.changed.emit()

    def _pick_range(self, days: int):
        self.days = days
        for d, b in self.range_buttons.items():
            b.setChecked(d == days)
        self.changed.emit()

    def types(self):
        for key, _text, types in T.FILTERS:
            if key == self.kind:
                return types
        return None

    def set_total(self, n: int):
        self.count.setText(f"{n:,} events")


class TimelineScreen(QWidget):
    """Filter bar over a virtualised list."""

    def __init__(self, theme: Theme, con, on_select):
        super().__init__()
        self.theme, self.con = theme, con
        self.on_select = on_select
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.model = TimelineModel(theme)
        self.bar = FilterBar(theme, T.count(con))
        self.bar.changed.connect(self.reload)
        col.addWidget(self.bar)
        self.list = TimelineList(theme, self.model)
        self.list.selectionModel().currentChanged.connect(self._current)
        col.addWidget(self.list, 1)
        self.reload()

    def reload(self):
        from datetime import date, timedelta
        start = None
        if self.bar.days:
            start = (date.today() - timedelta(days=self.bar.days)).isoformat()
        rows, stats = T.load(self.con, types=self.bar.types(), start=start,
                             end=date.today().isoformat())
        self.model.set_rows(rows)
        self.bar.set_total(stats["events"])
        first = self.model.next_event_row(-1)
        if first is not None:
            index = self.model.index(first)
            self.list.setCurrentIndex(index)
            # setCurrentIndex can fire before the view has a selection model
            # wired to the owning window; calling the handler makes the
            # inspector deterministic instead of timing-dependent
            self._current(index, None)

    def _current(self, current, _previous):
        if not current.isValid():
            return
        row = self.model.rows[current.row()]
        if row.kind == "event":
            self.on_select(row.event_id)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Down, Qt.Key_Up):
            idx = self.list.currentIndex()
            step = 1 if event.key() == Qt.Key_Down else -1
            nxt = self.model.next_event_row(idx.row(), step)
            if nxt is not None:
                self.list.setCurrentIndex(self.model.index(nxt))
                self.list.scrollTo(self.model.index(nxt),
                                   QAbstractItemView.EnsureVisible)
            return
        super().keyPressEvent(event)
