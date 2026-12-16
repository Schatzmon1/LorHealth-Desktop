"""Clinical history — what a clinician *documented*, not what the app infers."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit,
                               QFrame, QHBoxLayout, QHeaderView, QLineEdit,
                               QPushButton, QTableView, QVBoxLayout, QWidget)

from ..services import clinical as CL
from .records import _Table
from .shell import Inspector, label
from .theme import S1, S2, S3, S4, S5, Theme

STATUSES = ["active", "in_remission", "resolved", "historical", "suspected"]
PROC_CATEGORIES = ["surgery", "endoscopy", "imaging", "biopsy", "test", "therapy", "other"]
SEGMENTS = [("conditions", "Conditions"), ("procedures", "Procedures")]
COND_HEADERS = ["Condition", "Onset", "Status", "Code", "Source"]
PROC_HEADERS = ["Procedure", "Date", "Category", "Facility", "Source"]


class ClinicalScreen(QWidget):
    changed = Signal()

    def __init__(self, theme: Theme, con, day: date, tz_name="America/Chicago"):
        super().__init__()
        self.theme = theme
        self.con = con
        self.day = day
        self.tz = tz_name
        self.segment = "conditions"
        self.on_select = None

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S2)

        seg = QHBoxLayout()
        seg.setSpacing(S2)
        self.seg_buttons: dict[str, QPushButton] = {}
        for key, text in SEGMENTS:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background:{theme.fill}; color:{theme.ink2};"
                f" border:1px solid {theme.rule2}; border-radius:6px;"
                f" padding:5px 14px; font-size:{theme.t_meta}px; }}"
                f"QPushButton:checked {{ background:{theme.accent_soft};"
                f" color:{theme.accent}; border-color:{theme.accent};"
                f" font-weight:600; }}")
            b.setMinimumWidth(b.sizeHint().width() + 16)
            b.clicked.connect(lambda _f=False, k=key: self.set_segment(k))
            seg.addWidget(b)
            self.seg_buttons[key] = b
        seg.addStretch(1)
        col.addLayout(seg)

        self.form = self._form()
        col.addWidget(self.form)

        self.table = QTableView()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setStyleSheet(
            f"QTableView {{ background:{theme.panel}; color:{theme.ink};"
            f" font-size:{theme.t_base}px; selection-background-color:{theme.accent_soft}; }}"
            f"QTableView::item {{ padding:5px 8px; border-bottom:1px solid {theme.rule2}; }}"
            f"QTableView::item:selected {{ background:{theme.accent_soft}; color:{theme.ink}; }}"
            f"QHeaderView::section {{ background:{theme.panel}; color:{theme.ink3};"
            f" border:none; border-bottom:1px solid {theme.rule}; padding:5px 8px;"
            f" font-size:{theme.t_chip}px; letter-spacing:0.06em; }}")
        col.addWidget(self.table, 1)
        self.reload()

    def _form(self) -> QFrame:
        t = self.theme
        box = QFrame()
        box.setObjectName("card")
        box.setStyleSheet(
            f"QFrame#card {{ background:{t.panel}; border:1px solid {t.rule2};"
            f" border-radius:{t.radius}px; }} QLabel {{ background:transparent; }}")
        row = QHBoxLayout(box)
        row.setContentsMargins(S3, S2, S3, S2)
        row.setSpacing(S2)

        self.name = QLineEdit()
        self.name.setPlaceholderText("Name as documented — e.g. Hypertension")
        row.addWidget(self.name, 3)

        self.no_date = QCheckBox("no date")
        self.no_date.setToolTip("A known condition with no known onset is still "
                                "history. The app will not invent a date.")
        self.no_date.setChecked(True)
        row.addWidget(self.no_date)
        self.when = QDateEdit()
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("yyyy-MM-dd")
        self.when.setDate(QDate(self.day.year, self.day.month, self.day.day))
        self.when.setEnabled(False)
        self.no_date.toggled.connect(lambda on: self.when.setEnabled(not on))
        row.addWidget(self.when)

        self.second = QComboBox()
        row.addWidget(self.second)
        self.no_date.toggled.connect(self._sync_second)
        self._sync_second(True)

        self.save_btn = QPushButton("Add")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self._save)
        row.addWidget(self.save_btn)
        self.name.textChanged.connect(lambda _t: self.save_btn.setEnabled(
            bool(self.name.text().strip())))
        self.save_btn.setEnabled(False)
        return box

    def _sync_second(self, no_date: bool) -> None:
        self.second.clear()
        if self.segment == "conditions":
            self.second.addItems(STATUSES)
        else:
            self.second.addItems(PROC_CATEGORIES)

    def set_segment(self, key: str) -> None:
        self.segment = key
        for k, b in self.seg_buttons.items():
            b.setChecked(k == key)
        self._sync_second(self.no_date.isChecked())
        self.name.setPlaceholderText(
            "Name as documented — e.g. Hypertension" if key == "conditions"
            else "Procedure — e.g. Colonoscopy")
        self.reload()

    def reload(self) -> None:
        if self.segment == "conditions":
            rows = CL.conditions(self.con)
            data = [(r["name"], r["onset_date"] or "no date recorded",
                     r["status"], r["code"] or "—",
                     "document" if r["document_id"] else "no source")
                    for r in rows]
            self.model = _Table(COND_HEADERS, data,
                                [r["condition_id"] for r in rows])
        else:
            rows = CL.procedures(self.con)
            data = [(r["name"], r["local_date"], r["category"] or "—",
                     r["facility"] or "—",
                     "document attached" if r["document_id"] else "no document")
                    for r in rows]
            self.model = _Table(PROC_HEADERS, data, [r["procedure_id"] for r in rows])
        self.table.setModel(self.model)
        hdr = self.table.horizontalHeader()
        # NOT stretch-last: the last column (Findings) would be squeezed to the
        # leftover width and Qt would elide a real sentence into "removed, on…"
        hdr.setStretchLastSection(False)
        for c in range(self.model.columnCount()):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.selectionModel().currentRowChanged.connect(
            lambda cur, _prev: self._emit(cur))

    def _emit(self, idx):
        if idx.isValid() and getattr(self, "on_select", None):
            rid = self.model.id_at(idx.row())
            if rid is not None:
                self.on_select(self.segment, rid)

    def select_first(self) -> None:
        if self.model.rowCount() and getattr(self, "on_select", None):
            self.table.setCurrentIndex(self.model.index(0, 0))
            self.on_select(self.segment, self.model.id_at(0))

    def _save(self):
        name = self.name.text().strip()
        if not name:
            return
        if self.segment == "conditions":
            onset = None if self.no_date.isChecked() else self.when.date().toPython()
            CL.add_condition(self.con, name, onset=onset,
                             status=self.second.currentText(), tz_name=self.tz)
        else:
            from datetime import datetime, time
            when = datetime.combine(self.when.date().toPython(), time(9, 0))
            CL.add_procedure(self.con, name, when, self.tz,
                             category=self.second.currentText())
        self.name.clear()
        self.reload()
        self.changed.emit()

    def summary(self) -> str:
        c = len(CL.conditions(self.con))
        p = len(CL.procedures(self.con))
        return f"{c} condition(s) · {p} procedure(s) on file"


def clinical_inspector(theme: Theme, con, kind: str, rid: int) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    if kind == "conditions":
        r = CL.condition_detail(con, rid)
        if r is None:
            insp.add_text("Condition not found.")
            return insp
        insp.clinical_name = label(r["name"], theme, "section", wrap=True)
        insp.col.addWidget(insp.clinical_name)
        insp.add_text(f"{r['status'].replace('_', ' ')}")
        head("Onset")
        insp.add_text(r["onset_date"] or "No date recorded — not an unknown date, "
                                        "an undocumented one", "tiny", wrap=True)
        if r["code"]:
            head("Coded")
            insp.add_text(f"{r['code_system']} {r['code']}", "tiny")
        head("Source")
        insp.add_text(f"{r['document_title']}" if r["document_title"]
                      else "No document attached", "tiny", wrap=True)
        if r["provider"] or r["facility"]:
            insp.add_text(" · ".join(x for x in (r["provider"], r["facility"]) if x),
                          "tiny", wrap=True)
    else:
        r = CL.procedure_detail(con, rid)
        if r is None:
            insp.add_text("Procedure not found.")
            return insp
        insp.clinical_name = label(r["name"], theme, "section", wrap=True)
        insp.col.addWidget(insp.clinical_name)
        insp.add_text(f"{r['local_date']} · {r['category'] or 'uncategorised'}")
        head("Where")
        insp.add_text(" · ".join(x for x in (r["facility"], r["provider"]) if x)
                      or "not recorded", "tiny", wrap=True)
        head("Findings")
        insp.add_text(r["findings_text"] or "Not recorded.", "tiny", wrap=True)
        if r["outcome_text"]:
            head("Outcome")
            insp.add_text(r["outcome_text"], "tiny", wrap=True)

    head("Provenance")
    insp.add_text("Recorded from a document or by you. The app does not infer a "
                  "diagnosis, and an unverified entry is not counted in reports.",
                  "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
