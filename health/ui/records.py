"""S5 · Records — original documents and measurements, each with its source.

Two segments over one screen: the originals the user imported, and the numeric
results that came out of them (or were typed). A document is never summarised
away: the row is the file, and the inspector can open the file itself.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, Qt, QUrl,
                            Signal)
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QPushButton, QStackedWidget,
                               QTableView, QVBoxLayout, QWidget, QComboBox, QDateEdit, QLineEdit)

from ..services import records as R
from .shell import Inspector, label, rule_line
from .theme import S1, S2, S3, S4, S5, S6, Theme

DOC_FILTERS = [("all", "All"), ("lab", "Lab report"), ("imaging", "Imaging"),
               ("report", "Report"), ("note", "Note"), ("pathology", "Pathology"),
               ("discharge", "Discharge"), ("med_list", "Medication list")]
SEGMENTS = [("docs", "Documents"), ("labs", "Measurements")]

KIND_LABEL = {"report": "Report", "lab": "Lab", "imaging": "Imaging", "note": "Note",
              "discharge": "Discharge", "pathology": "Pathology",
              "med_list": "Medication list", "attachment": "Attachment",
              "other": "Other"}
STATE_LABEL = {"none": "no text", "queued": "queued", "extracted": "needs review",
               "failed": "extraction failed"}

DOC_HEADERS = ["Document", "Type", "Date", "Provider", "State"]
LAB_HEADERS = ["Reading", "Value", "Unit", "Normal range", "High/low", "Date", "Status"]


def _num(value_num, value_text) -> str:
    if value_num is None:
        return value_text or ""
    if float(value_num).is_integer():
        return f"{int(value_num):,}"
    return f"{value_num:g}"


def _range_text(row) -> str:
    if row["ref_text"]:
        return row["ref_text"]
    if row["ref_low"] is not None and row["ref_high"] is not None:
        return f"{row['ref_low']:g}–{row['ref_high']:g}"
    return "—"


def _size(n) -> str:
    if not n:
        return "—"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


class _Table(QAbstractTableModel):
    """A read-only table over already-fetched rows — no SQL in the view layer."""

    def __init__(self, headers, rows, ids, right_cols=(), tones=None):
        super().__init__()
        self.headers = list(headers)
        self.rows = list(rows)
        self.ids = list(ids)
        self.right_cols = set(right_cols)
        self.tones = tones or {}

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers[section]
        return None

    def data(self, idx, role=Qt.DisplayRole):
        if not idx.isValid():
            return None
        cell = self.rows[idx.row()][idx.column()]
        if role == Qt.DisplayRole:
            return "" if cell is None else str(cell)
        if role == Qt.TextAlignmentRole:
            if idx.column() in self.right_cols:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ForegroundRole:
            tone = self.tones.get((idx.row(), idx.column()))
            if tone:
                return QColor(tone)
        return None

    def id_at(self, row: int):
        return self.ids[row] if 0 <= row < len(self.ids) else None


#: name shown, name stored, default unit, kind
READING_PRESETS = [
    ("Weight", "Weight", "lb", "vital"),
    ("Blood pressure", "Blood pressure", "mmHg", "vital"),
    ("Pulse", "Pulse", "bpm", "vital"),
    ("Blood sugar", "Glucose", "mg/dL", "vital"),
    ("Temperature", "Temperature", "°F", "vital"),
    ("Oxygen level", "Oxygen saturation", "%", "vital"),
]


class ReadingForm(QFrame):
    """Type one reading: what, value, unit, when."""

    submitted = Signal(dict)

    def __init__(self, theme: Theme):
        super().__init__()
        from datetime import datetime
        self.theme = theme
        self.setObjectName("card")
        col = QVBoxLayout(self)
        col.setContentsMargins(S4, S3, S4, S3)
        col.setSpacing(S2)
        col.addWidget(label("Add a reading", theme, "section"))
        row = QHBoxLayout()
        row.setSpacing(S2)
        self.what = QComboBox()
        self.what.setEditable(True)
        for shown, _a, _u, _k in READING_PRESETS:
            self.what.addItem(shown)
        self.what.setToolTip("Pick one, or type any name such as Creatinine")
        self.what.setMinimumWidth(150)
        row.addWidget(self.what, 2)
        self.value = QLineEdit()
        self.value.setFixedWidth(90)
        row.addWidget(self.value)
        self.unit = QLineEdit()
        self.unit.setFixedWidth(72)
        self.unit.setToolTip("Unit, exactly as your scale, cuff or lab report shows it")
        row.addWidget(self.unit)
        self.date = QDateEdit()
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("d MMM yyyy")
        from PySide6.QtCore import QDate
        self.date.setDate(QDate.currentDate())
        self.date.setMaximumDate(QDate.currentDate())
        row.addWidget(self.date)
        self.time = QLineEdit(datetime.now().strftime("%H:%M"))
        self.time.setFixedWidth(64)
        self.time.setToolTip("Time of day, 24-hour clock")
        row.addWidget(self.time)
        self.save_btn = QPushButton("Save reading")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self.submit)
        row.addWidget(self.save_btn)
        col.addLayout(row)
        self.note = label("", theme, "tiny", wrap=True)
        col.addWidget(self.note)
        self.what.currentTextChanged.connect(self._what_changed)
        self.value.returnPressed.connect(self.submit)
        self.unit.returnPressed.connect(self.submit)
        self._what_changed(self.what.currentText())

    def _preset(self, text: str):
        for shown, analyte, unit, kind in READING_PRESETS:
            if shown.lower() == text.strip().lower():
                return shown, analyte, unit, kind
        return None

    def _what_changed(self, text: str) -> None:
        preset = self._preset(text)
        if preset is not None:
            self.unit.setText(preset[2])
        bp = preset is not None and preset[1] == "Blood pressure"
        self.value.setPlaceholderText("120/80" if bp else "Value")
        self.say("Type the two numbers with a slash, like 120/80." if bp else
                 "For a lab result, type its name and use the unit printed on "
                 "the report.")

    def say(self, text: str, error: bool = False) -> None:
        self.note.setText(text)
        self.note.setStyleSheet(
            f"color:{self.theme.danger_ink if error else self.theme.ink3};")

    def clear_value(self) -> None:
        self.value.clear()
        self.value.setFocus()

    def submit(self) -> None:
        name = self.what.currentText().strip()
        raw = self.value.text().strip().replace(",", ".")
        unit = self.unit.text().strip()
        if not name:
            self.say("Say what was measured, for example Weight.", error=True)
            return
        if not unit:
            self.say("Add the unit, for example lb or mg/dL.", error=True)
            return
        preset = self._preset(name)
        analyte = preset[1] if preset else name
        kind = preset[3] if preset else "lab"
        try:
            if analyte == "Blood pressure":
                top, _, bottom = raw.partition("/")
                values = [("Systolic BP", float(top), unit, "vital"),
                          ("Diastolic BP", float(bottom), unit, "vital")]
            else:
                values = [(analyte, float(raw), unit, kind)]
        except ValueError:
            self.say("Blood pressure needs two numbers, like 120/80."
                     if analyte == "Blood pressure" else
                     "The value must be a number.", error=True)
            return
        clock = self.time.text().strip()
        try:
            hh, _, mm = clock.partition(":")
            clock = f"{int(hh):02d}:{int(mm or 0):02d}"
            if not (0 <= int(hh) <= 23 and 0 <= int(mm or 0) <= 59):
                raise ValueError
        except ValueError:
            self.say("The time should look like 08:30.", error=True)
            return
        self.submitted.emit({"values": values,
                             "date": self.date.date().toString("yyyy-MM-dd"),
                             "time": clock})


class RecordsScreen(QWidget):
    """The originals and the numbers, side by side but never merged."""

    import_requested = Signal()
    changed = Signal()

    def __init__(self, theme: Theme, con, on_select=None, on_import=None,
                 tz_name: str = "America/Chicago"):
        super().__init__()
        self.theme = theme
        self.con = con
        self.tz = tz_name
        self.on_select = on_select
        self.segment = "docs"
        self.doc_filter = "all"
        self._docs = []
        self._labs = []
        self.models = {"docs": None, "labs": None}

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S3)

        self.reading_form = ReadingForm(theme)
        self.reading_form.submitted.connect(self.save_reading)
        col.addWidget(self.reading_form)

        seg_row = QHBoxLayout()
        seg_row.setSpacing(S2)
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
            b.clicked.connect(lambda _f=False, k=key: self.set_segment(k))
            seg_row.addWidget(b)
            self.seg_buttons[key] = b
        seg_row.addStretch(1)
        self.import_btn = QPushButton("Import document…")
        self.import_btn.setObjectName("ghost")
        self.import_btn.setCursor(Qt.PointingHandCursor)
        self.import_btn.setToolTip("The file is copied into the local store — "
                                   "the original never leaves this machine")
        if on_import is None:
            self.import_btn.clicked.connect(self.import_requested.emit)
        else:
            self.import_btn.clicked.connect(lambda _f=False: on_import())
        seg_row.addWidget(self.import_btn)
        col.addLayout(seg_row)

        # filter chips, only meaningful for documents
        self.filter_row = QWidget()
        chips = QHBoxLayout(self.filter_row)
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(S1)
        self.chip_buttons: dict[str, QPushButton] = {}
        for key, text in DOC_FILTERS:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{theme.ink2};"
                f" border:1px solid transparent; border-radius:11px;"
                f" padding:3px 9px; font-size:{theme.t_chip}px; }}"
                f"QPushButton:checked {{ background:{theme.chip_bg};"
                f" color:{theme.ink}; border-color:{theme.rule}; }}")
            b.clicked.connect(lambda _f=False, k=key: self.set_filter(k))
            chips.addWidget(b)
            self.chip_buttons[key] = b
        chips.addStretch(1)
        col.addWidget(self.filter_row)

        self.stack = QStackedWidget()
        self.doc_view = self._make_view()
        self.lab_view = self._make_view()
        self.empty = QWidget()
        ecol = QVBoxLayout(self.empty)
        ecol.setContentsMargins(0, S6, 0, 0)
        ecol.setSpacing(S2)
        self.empty_title = label("", theme, "section")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_body = label("", theme, "tiny", wrap=True)
        self.empty_body.setAlignment(Qt.AlignCenter)
        ecol.addWidget(self.empty_title)
        ecol.addWidget(self.empty_body)
        ecol.addStretch(1)
        self.stack.addWidget(self.doc_view)
        self.stack.addWidget(self.lab_view)
        self.stack.addWidget(self.empty)
        col.addWidget(self.stack, 1)

        self.reload()

    # -- construction helpers ------------------------------------------------
    def _make_view(self) -> QTableView:
        t = self.theme
        v = QTableView()
        v.setShowGrid(False)
        v.setWordWrap(False)
        v.setAlternatingRowColors(False)
        v.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.setSelectionMode(QAbstractItemView.SingleSelection)
        v.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.setFocusPolicy(Qt.StrongFocus)
        v.verticalHeader().setVisible(False)
        v.verticalHeader().setDefaultSectionSize(34)
        v.horizontalHeader().setHighlightSections(False)
        v.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        v.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        v.setStyleSheet(
            f"QTableView {{ background:{t.panel}; color:{t.ink};"
            f" font-size:{t.t_base}px; selection-background-color:{t.accent_soft}; }}"
            f"QTableView::item {{ padding:6px 8px;"
            f" border-bottom:1px solid {t.rule2}; }}"
            f"QTableView::item:selected {{ background:{t.accent_soft};"
            f" color:{t.ink}; }}"
            f"QHeaderView::section {{ background:{t.panel}; color:{t.ink3};"
            f" border:none; border-bottom:1px solid {t.rule}; padding:6px 8px;"
            f" font-size:{t.t_chip}px; letter-spacing:0.06em; }}")
        # a view has no selection model until it has a model: seed an empty one
        # so the signal can be connected once, before the first reload
        v.setModel(_Table([], [], []))
        v.selectionModel().currentRowChanged.connect(
            lambda cur, _prev, view=v: self._selected(view, cur))
        return v

    # -- typed readings ------------------------------------------------------
    def save_reading(self, data: dict) -> None:
        from datetime import datetime
        when = datetime.strptime(f"{data['date']} {data['time']}", "%Y-%m-%d %H:%M")
        try:
            for analyte, value, unit, kind in data["values"]:
                R.add_measurement(self.con, analyte, value, unit, when, self.tz,
                                  kind=kind)
        except Exception as exc:        # shown on the form, never swallowed
            self.reading_form.say(f"Not saved: {exc}", error=True)
            return
        self.reading_form.clear_value()
        self.reading_form.say("Saved. Add another, or pick a row to see its details.")
        self.reload()
        self.set_segment("labs")
        self.changed.emit()

    # -- state ---------------------------------------------------------------
    def set_segment(self, key: str):
        self.segment = key
        for k, b in self.seg_buttons.items():
            b.setChecked(k == key)
        self.filter_row.setVisible(key == "docs")
        self._sync_stack()
        self.select_first()

    def set_filter(self, key: str):
        self.doc_filter = key
        for k, b in self.chip_buttons.items():
            b.setChecked(k == key)
        self.reload()

    def _fit_columns(self, view: QTableView) -> None:
        hdr = view.horizontalHeader()
        hdr.setStretchLastSection(False)
        for c in range(view.model().columnCount()):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)

    def _sync_stack(self) -> None:
        model = self.models[self.segment]
        if model is None or model.rowCount() == 0:
            if self.segment == "docs":
                self.empty_title.setText("No documents yet")
                self.empty_body.setText(
                    "Use “Import document…” to keep a copy of a lab report, "
                    "scan or letter here. The original file is left untouched.")
            else:
                self.empty_title.setText("No readings yet")
                self.empty_body.setText(
                    "Type a weight, blood pressure or lab value in the box "
                    "above and it will be listed here.")
            self.stack.setCurrentWidget(self.empty)
            return
        self.stack.setCurrentWidget(self.doc_view if self.segment == "docs"
                                    else self.lab_view)

    def reload(self) -> None:
        self._docs = R.list_documents(self.con, kind=self.doc_filter)
        tone = {}
        rows = []
        for i, d in enumerate(self._docs):
            state = STATE_LABEL.get(d["extraction_state"], d["extraction_state"])
            rows.append((d["title"], KIND_LABEL.get(d["kind"], d["kind"]),
                         d["doc_date"] or "—", d["provider"] or "—", state))
            if d["extraction_state"] == "extracted" and not d["verified_at_utc"]:
                tone[(i, 4)] = self.theme.amber_ink
        self.models["docs"] = _Table(DOC_HEADERS, rows,
                                     [d["document_id"] for d in self._docs],
                                     right_cols=(), tones=tone)
        self.doc_view.setModel(self.models["docs"])
        self._fit_columns(self.doc_view)

        self._labs = R.list_measurements(self.con)
        tone = {}
        rows = []
        for i, r in enumerate(self._labs):
            status = ("unverified" if r["verification_status"] == "unverified"
                      else "rejected" if r["verification_status"] == "rejected"
                      else "confirmed")
            rows.append((r["analyte"], _num(r["value_num"], r["value_text"]),
                         r["unit"], _range_text(r), r["abnormal_flag"] or "",
                         r["local_date"], status))
            if r["abnormal_flag"] in ("L", "H", "LL", "HH", "A"):
                tone[(i, 4)] = self.theme.danger_ink
            if status == "unverified":
                tone[(i, 6)] = self.theme.amber_ink
            elif status == "rejected":
                tone[(i, 6)] = self.theme.ink3
        self.models["labs"] = _Table(LAB_HEADERS, rows,
                                     [r["measurement_id"] for r in self._labs],
                                     right_cols=(1,), tones=tone)
        self.lab_view.setModel(self.models["labs"])
        self._fit_columns(self.lab_view)
        self._sync_stack()
        self._update_seg_labels()

    def _update_seg_labels(self) -> None:
        for key, base, n in (("docs", "Documents", len(self._docs)),
                             ("labs", "Readings", len(self._labs))):
            b = self.seg_buttons[key]
            b.setText(f"{base} · {n}")
            b.setMinimumWidth(b.sizeHint().width() + 6)

    # -- selection -----------------------------------------------------------
    def _selected(self, view: QTableView, cur: QModelIndex):
        if not cur.isValid() or self.on_select is None:
            return
        model = view.model()
        rid = model.id_at(cur.row())
        if rid is None:
            return
        self.on_select("docs" if view is self.doc_view else "labs", rid)

    def select_first(self) -> None:
        view = self.doc_view if self.segment == "docs" else self.lab_view
        model = view.model()
        if model is None or model.rowCount() == 0:
            return
        view.setCurrentIndex(model.index(0, 0))
        self._selected(view, model.index(0, 0))

    def doc_count(self) -> int:
        return len(self._docs)

    def lab_count(self) -> int:
        return len(self._labs)

    def first_title(self) -> str:
        return self._docs[0]["title"] if self._docs else ""

    def summary_text(self) -> str:
        return (f"{len(self._docs)} documents · {len(self._labs)} measurements "
                f"· originals kept locally")


# ---------------------------------------------------------------------------
# Inspectors
# ---------------------------------------------------------------------------
def _head(insp: Inspector, theme: Theme, text: str):
    lb = label(text.upper(), theme, "section")
    lb.setContentsMargins(0, S3, 0, S2)
    insp.col.addWidget(lb)


def doc_inspector(theme: Theme, con, document_id: int) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme
    d = R.document_detail(con, document_id)
    if d is None:
        insp.add_text("Document not found.")
        return insp
    insp.doc_title = label(d["title"], theme, "section", wrap=True)
    insp.col.addWidget(insp.doc_title)
    meta = " · ".join(x for x in (KIND_LABEL.get(d["kind"], d["kind"]),
                                  d["doc_date"] or "no date recorded") if x)
    insp.add_text(meta)
    if d["provider"] or d["facility"]:
        _head(insp, theme, "Source")
        insp.add_text(" · ".join(x for x in (d["provider"], d["facility"]) if x),
                      "meta")
    _head(insp, theme, "File")
    insp.add_text(f"{d['file_name']}\n{_size(d['byte_size'])} · "
                  f"sha256 {d['sha256'][:12]}…", "tiny")
    _head(insp, theme, "Extraction")
    state = STATE_LABEL.get(d["extraction_state"], d["extraction_state"])
    if d["extraction_state"] == "none":
        insp.add_text("No text extracted. The original is stored and openable; "
                      "nothing was guessed from it.", "tiny")
    else:
        insp.add_text(f"{state} · {d['extracted_at_utc'][:10] if d['extracted_at_utc'] else ''}"
                      .rstrip(" ·"), "tiny")
        if d["verified_at_utc"]:
            insp.add_text(f"Accepted by you on {d['verified_at_utc'][:10]}", "tiny")
        else:
            insp.add_text("Awaiting your confirmation in Review.", "tiny")
    _head(insp, theme, "Linked results")
    lab_count = d["linked_labs"] or 0
    insp.add_text(f"{lab_count} measurement(s) point at this document"
                  if lab_count else "No measurements linked to this document yet")
    path = R.document_path(con, document_id)
    open_btn = QPushButton("Open original")
    open_btn.setObjectName("ghost")
    open_btn.setCursor(Qt.PointingHandCursor)
    open_btn.setEnabled(bool(path is not None and path.exists()))
    open_btn.setToolTip(str(path) if path is not None else "File missing from the store")
    if path is not None:
        open_btn.clicked.connect(
            lambda _f=False, p=str(path): QDesktopServices.openUrl(QUrl.fromLocalFile(p)))
    insp.col.addWidget(open_btn)
    insp.col.addStretch(1)
    return insp


def lab_inspector(theme: Theme, con, measurement_id: int) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme
    r = R.measurement_detail(con, measurement_id)
    if r is None:
        insp.add_text("Measurement not found.")
        return insp
    insp.lab_name = label(r["analyte"], theme, "section", wrap=True)
    insp.col.addWidget(insp.lab_name)
    insp.add_text(f"{_num(r['value_num'], r['value_text'])} {r['unit']}")
    _head(insp, theme, "Reference range")
    insp.add_text(f"{_range_text(r)} {r['unit']} · as reported"
                  if not r["ref_text"] else f"{r['ref_text']} · as reported", "tiny")
    if r["abnormal_flag"]:
        src = "flagged by the laboratory" if r["flag_source"] == "reported" \
            else "flagged by this app"
        insp.add_text(f"Abnormal {r['abnormal_flag']} · {src}", "tiny")
    _head(insp, theme, "Provenance")
    insp.add_text(f"{r['lab_name'] or 'no laboratory recorded'}"
                  f"\n{r['facility'] or ''}".rstrip(), "tiny")
    if r["document_id"]:
        doc = R.document_detail(con, r["document_id"])
        insp.add_text(f"From “{doc['title']}”"
                      + (f" · page {r['document_page']}" if r["document_page"] else ""),
                      "tiny")
    else:
        insp.add_text("Entered by you — no source document", "tiny")
    status = r["verification_status"]
    if status == "unverified":
        insp.add_text("Unverified: this value is not counted until you accept it "
                      "in Review.", "tiny", wrap=True)
    elif status == "rejected":
        insp.add_text("Rejected by you — kept in the record, excluded from reports.",
                      "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
