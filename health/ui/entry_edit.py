"""Edit or delete any saved entry that is not a meal.

The form is built from services.entries, so every kind of entry (symptom,
reading, activity, sleep, condition, procedure, dose, cycle day, document,
note, medication) gets the same sheet: its fields, Save changes, and Delete.
Delete asks once more before it acts. Nothing is written until Save, and a
refused save says why in red on the sheet instead of closing.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from ..services import entries as EN
from .shell import label, rule_line
from .theme import S1, S2, S3, S4, Theme

NOT_SET = "—"


def _nice(choice: str) -> str:
    return EN.DOSE_STATUS.get(choice, choice.replace("_", " "))


class EditEntryPanel(QWidget):
    saved = Signal(object)
    dismissed = Signal()

    def __init__(self, theme: Theme, con, ref, on_save, on_delete):
        super().__init__()
        self.theme, self.con = theme, con
        self.entry = EN.load(con, ref)
        self.ref = self.entry.ref
        self.on_save, self.on_delete = on_save, on_delete
        self.inputs: dict[str, QWidget] = {}
        self._armed = False
        self.setFixedWidth(560)

        col = QVBoxLayout(self)
        col.setContentsMargins(S4, S3, S4, S2)
        col.setSpacing(S2)

        head = QHBoxLayout()
        what = EN.KIND_TITLES.get(self.entry.kind, "entry")
        t = label(f"Edit {what}", theme, "section")
        t.setStyleSheet(f"color:{theme.ink}; font-size:{theme.t_section}px;"
                        f" font-weight:bold;")
        head.addWidget(t)
        head.addStretch(1)
        head.addWidget(label("Esc cancels", theme, "tiny"))
        col.addLayout(head)
        sub = label(self.entry.title, theme, "meta")
        col.addWidget(sub)
        col.addWidget(rule_line(theme))

        grid = QGridLayout()
        grid.setHorizontalSpacing(S3)
        grid.setVerticalSpacing(S1 + 2)
        for i, f in enumerate(self.entry.fields):
            lb = label(f.label + (" *" if f.required else ""), theme, "tiny")
            grid.addWidget(lb, i, 0, Qt.AlignRight | Qt.AlignTop if f.kind == "long"
                           else Qt.AlignRight | Qt.AlignVCenter)
            w = self._widget(f)
            self.inputs[f.key] = w
            grid.addWidget(w, i, 1)
        grid.setColumnStretch(1, 1)
        col.addLayout(grid)

        self.message = label("", theme, "tiny", wrap=True)
        self.message.setStyleSheet(f"color:{theme.danger_ink};")
        self.message.hide()
        col.addWidget(self.message)

        note = label("Changes are saved with the old values in the audit log.",
                     theme, "tiny", wrap=True)
        note.setStyleSheet(f"color:{theme.ink3};")
        col.addWidget(note)

        footer = QHBoxLayout()
        footer.setSpacing(S2)
        self.save_btn = QPushButton("No changes")
        self.save_btn.setObjectName("primary")
        self.save_btn.setStyleSheet(
            f"QPushButton#primary {{ background:{theme.ink}; color:{theme.bg};"
            f" border:1px solid {theme.ink}; padding:5px 16px; font-weight:bold;"
            f" font-size:{theme.t_base}px; }}"
            f"QPushButton#primary:disabled {{ background:{theme.panel_alt};"
            f" color:{theme.ink3}; border-style:dashed; border-color:{theme.rule}; }}")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self._save)
        footer.addWidget(self.save_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("tiny")
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.dismissed.emit)
        footer.addWidget(self.cancel_btn)
        footer.addStretch(1)
        self.delete_btn = QPushButton(self.entry.delete_label)
        self.delete_btn.setObjectName("tiny")
        self.delete_btn.setCursor(Qt.PointingHandCursor)
        self.delete_btn.setToolTip(self.entry.delete_note)
        self.delete_btn.clicked.connect(self._delete)
        footer.addWidget(self.delete_btn)
        col.addLayout(footer)
        self.delete_note = label(self.entry.delete_note, theme, "tiny", wrap=True)
        self.delete_note.setStyleSheet(f"color:{theme.ink3};")
        self.delete_note.hide()
        col.addWidget(self.delete_note)
        self._update()

    # -- fields ---------------------------------------------------------
    def _widget(self, f: EN.Field) -> QWidget:
        if f.kind == "choice":
            w = QComboBox()
            w.setFixedHeight(30)
            if not f.required:
                w.addItem(NOT_SET, None)
            for c in f.choices:
                w.addItem(_nice(c), c)
            idx = w.findData(f.value)
            if idx < 0 and f.value is not None:
                w.addItem(_nice(str(f.value)), f.value)
                idx = w.count() - 1
            w.setCurrentIndex(max(idx, 0))
            w.currentIndexChanged.connect(lambda _i: self._update())
            return w
        if f.kind == "long":
            w = QPlainTextEdit(f.value or "")
            w.setFixedHeight(64)
            w.textChanged.connect(self._update)
            return w
        w = QLineEdit("" if f.value is None else EN._num(f.value))
        w.setMinimumHeight(30)
        hint = f.hint or {"date": "YYYY-MM-DD", "time": "HH:MM"}.get(f.kind, "")
        if hint:
            w.setPlaceholderText(hint)
        if f.kind in ("time", "int", "number"):
            w.setFixedWidth(120)
        elif f.kind == "date":
            w.setFixedWidth(140)
        w.textChanged.connect(lambda _t: self._update())
        return w

    def raw(self) -> dict:
        out = {}
        for key, w in self.inputs.items():
            if isinstance(w, QComboBox):
                out[key] = w.currentData()
            elif isinstance(w, QPlainTextEdit):
                out[key] = w.toPlainText()
            else:
                out[key] = w.text()
        return out

    def set_value(self, key: str, value) -> None:
        """Used by tests and shortcuts: put a value in a field as if typed."""
        w = self.inputs[key]
        if isinstance(w, QComboBox):
            w.setCurrentIndex(w.findData(value))
        elif isinstance(w, QPlainTextEdit):
            w.setPlainText(value)
        else:
            w.setText(str(value))

    def pending(self) -> dict | None:
        """Changed fields, or None when what is typed can't be read yet."""
        try:
            return EN.changed(self.entry, EN.clean(self.entry, self.raw()))
        except ValueError as exc:
            self._problem = str(exc)
            return None

    def _update(self) -> None:
        self._problem = ""
        diff = self.pending()
        if diff is None:
            self.save_btn.setEnabled(False)
            self.save_btn.setText("Check the fields")
            self.save_btn.setToolTip(self._problem)
        else:
            self.save_btn.setEnabled(bool(diff))
            self.save_btn.setText("Save changes" if diff else "No changes")
            self.save_btn.setToolTip("")

    def _say(self, text: str) -> None:
        self.message.setText(text)
        self.message.setVisible(bool(text))

    # -- actions --------------------------------------------------------
    def _save(self):
        diff = self.pending()
        if diff is None:
            self._say(f"Not saved: {self._problem}")
            return
        if not diff:
            return
        try:
            result = self.on_save(self.ref, self.raw())
        except Exception as exc:       # the reason is shown, never swallowed
            self._say(f"Not saved: {exc}")
            return
        self.saved.emit(result)

    def _delete(self):
        if not self._armed:
            self._armed = True
            self.delete_btn.setText(f"Yes, {self.entry.delete_label.lower()}")
            self.delete_btn.setStyleSheet(
                f"QPushButton {{ color:{self.theme.danger_ink};"
                f" border:1px solid {self.theme.danger_ink}; padding:4px 10px; }}")
            self.delete_note.show()
            return
        try:
            result = self.on_delete(self.ref)
        except Exception as exc:
            self._say(f"Not deleted: {exc}")
            return
        self.saved.emit(result)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismissed.emit()
            return
        super().keyPressEvent(event)
