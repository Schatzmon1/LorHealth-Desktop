"""S5 · Review — the queue of facts that are not yet the user's record.

Spec §6.2: extracted values stay proposals until an explicit confirmation.
So this screen is not a notification list. Each row is a decision, and the
only two things that fit are Accept and Reject. Nothing here is in a total.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ..services import records as R
from .shell import Inspector, label
from .theme import S1, S2, S3, S4, S5, Theme

KIND_TITLE = {"measurement": "Measurement", "meal_item": "Food item",
              "document": "Document text", "condition": "Condition",
              "procedure": "Procedure", "activity_session": "Activity",
              "sleep_record": "Sleep"}
#: fixed order on screen: numbers first, then prose, then events
KIND_ORDER = ("measurement", "meal_item", "condition", "procedure",
              "activity_session", "sleep_record", "document")


def _describe(item) -> str:
    table = item["record_table"]
    if table == "measurement":
        val = item["value"]
        if val is None:
            return ""
        text = f"{int(val):,}" if float(val).is_integer() else f"{val:g}"
        return f"{text} {item['unit'] or ''}".strip()
    if table in ("activity_session", "sleep_record"):
        if item["value"] is None:
            return ""
        return f"{int(item['value'])} {item['unit'] or ''}".strip()
    if table in ("condition", "procedure", "document"):
        return ""
    if table == "meal_item":
        qty = item["value"]
        qty_text = (f"{int(qty):,}" if qty is not None and float(qty).is_integer()
                    else f"{qty:g}" if qty is not None else "")
        return f"{qty_text} {item['unit'] or ''}".strip()
    return "extracted text"


class ReviewRow(QFrame):
    """One pending decision. Two buttons, no third option."""

    decided = Signal(str)

    def __init__(self, theme: Theme, item, on_accept, on_reject):
        super().__init__()
        self.theme = theme
        self.item = item
        self._accept = on_accept
        self._reject = on_reject
        self.setObjectName("card")
        self.setStyleSheet(
            f"QFrame#card {{ background:{theme.panel};"
            f" border:1px solid {theme.rule2}; border-radius:{theme.radius}px; }}"
            f" QLabel {{ background:transparent; }}")

        col = QVBoxLayout(self)
        col.setContentsMargins(S3, S3, S3, S3)
        col.setSpacing(S1)

        top = QHBoxLayout()
        top.setSpacing(S2)
        kind = label(KIND_TITLE.get(item["record_table"], item["record_table"]).upper(),
                     theme, "section")
        top.addWidget(kind)
        top.addStretch(1)
        value = _describe(item)
        if value:
            top.addWidget(label(value, theme, "meta"))
        col.addLayout(top)

        self.title = label(item["label"] or "—", theme, "base", wrap=True)
        col.addWidget(self.title)

        source = []
        if item["doc_title"]:
            source.append(f"from “{item['doc_title']}”")
        else:
            source.append("no source document")
        if item["seen_on"]:
            source.append(str(item["seen_on"]))
        col.addWidget(label(" · ".join(source), theme, "tiny"))

        buttons = QHBoxLayout()
        buttons.setSpacing(S2)
        buttons.addStretch(1)
        self.reject_btn = QPushButton("Reject")
        self.reject_btn.setObjectName("ghost")
        self.reject_btn.setCursor(Qt.PointingHandCursor)
        self.reject_btn.setToolTip("Keep the row for the audit trail, exclude it "
                                   "from totals and reports")
        self.reject_btn.clicked.connect(self.reject)
        buttons.addWidget(self.reject_btn)
        self.accept_btn = QPushButton("Accept")
        self.accept_btn.setObjectName("primary")
        self.accept_btn.setCursor(Qt.PointingHandCursor)
        self.accept_btn.setToolTip("Confirm this value as your own record")
        self.accept_btn.clicked.connect(self.accept)
        buttons.addWidget(self.accept_btn)
        col.addLayout(buttons)

    def accept(self):
        self._accept(self.item)

    def reject(self):
        self._reject(self.item)


class ReviewScreen(QWidget):
    resolved = Signal()

    def __init__(self, theme: Theme, con, on_change=None):
        super().__init__()
        self.theme = theme
        self.con = con
        self.on_change = on_change
        self.rows: list[ReviewRow] = []

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S2)

        self.count_label = label("", theme, "numeral")
        col.addWidget(self.count_label)
        self.lede = label("", theme, "tiny", wrap=True)
        col.addWidget(self.lede)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background:transparent; }")
        self.body = QWidget()
        self.body_col = QVBoxLayout(self.body)
        self.body_col.setContentsMargins(0, S2, 0, 0)
        self.body_col.setSpacing(S2)
        self.scroll.setWidget(self.body)
        col.addWidget(self.scroll, 1)
        self.reload()

    def reload(self) -> None:
        while self.body_col.count():
            item = self.body_col.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.rows = []
        items = R.review_items(self.con)
        n = len(items)
        self.count_label.setText(f"{n} item{'s' if n != 1 else ''} waiting"
                                 if n else "Nothing to review")
        self.lede.setText(
            "Values taken from documents are proposals until you accept them. "
            "They are excluded from totals, trends and reports until then — "
            "accepting writes your confirmation into the audit log."
            if n else
            "Every value on file has been confirmed or rejected by you. "
            "New imports and OCR extractions land here first.")
        by_kind: dict[str, list] = {}
        for it in items:
            by_kind.setdefault(it["record_table"], []).append(it)
        for table in KIND_ORDER:
            group = by_kind.get(table) or []
            if not group:
                continue
            head = label(f"{KIND_TITLE.get(table, table).upper()} · {len(group)}",
                         self.theme, "section")
            head.setContentsMargins(0, S2, 0, 0)
            self.body_col.addWidget(head)
            for it in group:
                row = ReviewRow(self.theme, it, self._accept, self._reject)
                self.body_col.addWidget(row)
                self.rows.append(row)
        self.body_col.addStretch(1)

    def _act(self, item, status: str) -> None:
        note = ("accepted in Review" if status == "confirmed"
                else "rejected in Review")
        R.set_verification(self.con, item["record_table"], item["record_id"],
                           status, note=note)
        self.reload()
        self.resolved.emit()
        if self.on_change is not None:
            self.on_change(status, item)

    def _accept(self, item):
        self._act(item, "confirmed")

    def _reject(self, item):
        self._act(item, "rejected")

    def row_count(self) -> int:
        return len(self.rows)

    def accept_first(self) -> None:
        if self.rows:
            self.rows[0].accept()


def review_inspector(theme: Theme, con) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    items = R.review_items(con)
    counts: dict[str, int] = {}
    for it in items:
        counts[it["record_table"]] = counts.get(it["record_table"], 0) + 1

    head("Waiting on you")
    if not items:
        insp.add_text("Nothing pending. Imported values still land here first.")
    else:
        for table, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            insp.add_text(f"{n} · {KIND_TITLE.get(table, table).lower()}", "meta")

    head("Why this queue exists")
    insp.add_text("A number read from a document is a claim about you, not a "
                  "fact. The spec requires explicit confirmation before it "
                  "becomes a structured record — so nothing here is counted, "
                  "charted or exported until you decide.", "tiny", wrap=True)

    head("What rejection does")
    insp.add_text("Rejected rows are not deleted. They stay in the audit log, "
                  "excluded from totals and reports, so a misread value is "
                  "visible as a decision rather than quietly gone.", "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
