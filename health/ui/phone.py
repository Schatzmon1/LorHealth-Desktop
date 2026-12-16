"""Phone · bring entries in from the phone app (iPhone or Android), and set the
phone up.

Importing is a preview first. The person sees every entry the file holds,
what will happen to it (new, changed, deleted on the phone, already here, or
cannot be imported and why), and unticks anything they do not want. Nothing
is written until they press Import.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
                               QInputDialog, QLineEdit, QMessageBox, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from ..services import inbox as IN
from ..services import phone_sync as PS
from .shell import Inspector, label, pill
from .theme import S1, S2, S3, S4, S5, Theme

ACTION_TEXT = {"add": ("New", "accent"), "update": ("Changed on phone", "warn"),
               "delete": ("Deleted on phone", "danger"), "skip": ("Already here", "neutral"),
               "cannot": ("Cannot import", "danger")}


def _card(theme: Theme) -> QFrame:
    fr = QFrame()
    fr.setObjectName("card")
    fr.setStyleSheet(
        f"QFrame#card {{ background:{theme.panel}; border:1px solid {theme.rule2};"
        f" border-radius:{theme.radius}px; }} QLabel {{ background:transparent; }}")
    return fr


def _button(text: str, primary=False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("primary" if primary else "ghost")
    b.setCursor(Qt.PointingHandCursor)
    return b


class UnknownMedsCard(QFrame):
    """Medications named in the file that this PC does not have yet. One click
    puts each on file (taken as needed), and its doses can then be imported.
    The name can be corrected first, and the kind is guessed but changeable."""

    def __init__(self, theme: Theme, con, unknown: list[dict], tz_name: str, on_added):
        super().__init__()
        self.setObjectName("medsCard")
        self.setStyleSheet(f"QFrame#medsCard {{ background:{theme.panel_alt};"
                           f" border:1px solid {theme.rule}; border-radius:6px; }}"
                           " QLabel { background:transparent; }")
        self.con, self.tz, self.on_added = con, tz_name, on_added
        col = QVBoxLayout(self)
        col.setContentsMargins(S3, S2, S3, S2)
        col.setSpacing(S1)
        n = len(unknown)
        col.addWidget(label(
            f"{n} medication{'s' if n != 1 else ''} not on this PC yet", theme, "base"))
        col.addWidget(label(
            "Check each name (the phone can mishear them; a suggestion appears when one "
            "looks close), then click Add. It goes into your medications, and any doses "
            "below can then be imported. Set the times later under Medications.",
            theme, "tiny", wrap=True))
        self.lines: list[tuple[dict, QLineEdit, QComboBox, QPushButton]] = []
        for med in unknown:
            row = QHBoxLayout()
            row.setSpacing(S2)
            name = QLineEdit(med["name"])
            name.setFixedWidth(200)
            name.setToolTip("Correct the spelling if the phone misheard it")
            row.addWidget(name)
            kind = QComboBox()
            for code, text in PS.KINDS:
                kind.addItem(text, code)
            codes = [c for c, _ in PS.KINDS]
            kind.setCurrentIndex(codes.index(med["kind"]) if med["kind"] in codes else 0)
            row.addWidget(kind)
            bits = []
            if med.get("amount"):
                bits.append(f"{med['amount']:g} {med.get('unit') or ''}".strip())
            if med.get("per_dose"):
                bits.append(f"× {med['per_dose']}")
            if med.get("as_needed"):
                bits.append("as needed")
            if med["count"]:
                bits.append(f"{med['count']} dose{'s' if med['count'] != 1 else ''}")
            row.addWidget(label(" · ".join(bits), theme, "tiny"))
            hint = None
            if med.get("suggest"):
                hint = QPushButton(f"{med['suggest']}?")
                hint.setObjectName("tiny")
                hint.setCursor(Qt.PointingHandCursor)
                hint.setToolTip(f"Use the name {med['suggest']}")
                hint.clicked.connect(
                    lambda _f=False, e=name, s=med["suggest"]: e.setText(s))
                row.addWidget(hint)
            row.addStretch(1)
            btn = _button("Add", primary=True)
            btn.clicked.connect(lambda _f=False, m=med, e=name, k=kind: self.add(m, e, k))
            row.addWidget(btn)
            col.addLayout(row)
            name.hint = hint
            self.lines.append((med, name, kind, btn))
        if n > 1:
            bar = QHBoxLayout()
            bar.addStretch(1)
            every = _button(f"Add all {n}")
            every.clicked.connect(self.add_all)
            bar.addWidget(every)
            col.addLayout(bar)

    def add(self, med: dict, name_field: QLineEdit, kind: QComboBox, redraw=True) -> str:
        name = " ".join(name_field.text().split())
        if not name:
            name_field.setFocus()
            return ""
        PS.add_medication(self.con, name, heard=med["name"], kind=kind.currentData(),
                          amount=med.get("amount"), unit=med.get("unit"),
                          starts_on=med.get("first_date") or None, tz_name=self.tz,
                          as_needed=med.get("as_needed") or not med.get("listed"),
                          per_dose=med.get("per_dose"))
        if redraw:
            self.on_added([(med["name"], name)])
        return name

    def add_all(self):
        done = []
        for med, field, kind, _b in self.lines:
            name = self.add(med, field, kind, redraw=False)
            if name:
                done.append((med["name"], name))
        if done:
            self.on_added(done)


class ChangeRow(QFrame):
    def __init__(self, theme: Theme, change: PS.Change):
        super().__init__()
        self.change = change
        row = QHBoxLayout(self)
        row.setContentsMargins(S2, S1, S2, S1)
        row.setSpacing(S2)
        self.check = QCheckBox()
        self.check.setChecked(change.selected)
        self.check.setEnabled(change.action not in ("skip", "cannot"))
        self.check.toggled.connect(self._toggled)
        row.addWidget(self.check)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label(change.summary, theme, "base", wrap=True))
        sub = change.when + (f" · {change.problem}" if change.problem else "")
        col.addWidget(label(sub, theme, "tiny", wrap=True))
        # an entry read from a spoken note shows the words and every guess
        entry = change.entry
        self.heard_label = None
        if entry.get("say_id") and change.action not in ("cannot", "delete"):
            self.heard_label = label(f"said: “{entry.get('heard', '')}”", theme, "tiny",
                                     wrap=True)
            self.heard_label.setStyleSheet(f"color:{theme.ink2}; font-style:italic;")
            col.addWidget(self.heard_label)
            if entry.get("assumptions"):
                guess = label("assumed: " + "; ".join(entry["assumptions"]), theme,
                              "tiny", wrap=True)
                guess.setStyleSheet(f"color:{theme.amber_ink};")
                col.addWidget(guess)
        row.addLayout(col, 1)
        text, tone = ACTION_TEXT[change.action]
        row.addWidget(pill(text, theme, tone))

    def _toggled(self, on: bool):
        self.change.selected = on


class PhoneScreen(QWidget):
    def __init__(self, theme: Theme, con, tz_name: str, say=None, after_import=None):
        super().__init__()
        self.theme, self.con, self.tz = theme, con, tz_name
        self.say = say or (lambda _t: None)
        self.after_import = after_import
        self.payload = None
        self.changes: list[PS.Change] = []
        self.rows: list[ChangeRow] = []
        self.loaded_sha: str | None = None       # the file now in the preview
        self.inbox_found: list = []              # new files in the inbox folder
        self.inbox_review: list[str] = []        # inbox files the preview covers

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.col = QVBoxLayout(body)
        self.col.setContentsMargins(S5, S4, S5, S4)
        self.col.setSpacing(S3)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        # -- inbox: the folder phone files arrive in (Drive, OneDrive, Downloads)
        box = _card(theme)
        bc = QVBoxLayout(box)
        bc.setContentsMargins(S4, S3, S4, S3)
        bc.setSpacing(S2)
        bc.addWidget(label("Inbox folder", theme, "section"))
        self.inbox_where = label("", theme, "meta", wrap=True)
        bc.addWidget(self.inbox_where)
        self.inbox_status = label("", theme, "base", wrap=True)
        bc.addWidget(self.inbox_status)
        brow = QHBoxLayout()
        self.review_btn = _button("Review it", primary=True)
        self.review_btn.clicked.connect(self.review_inbox)
        brow.addWidget(self.review_btn)
        self.dismiss_btn = _button("Not this one")
        self.dismiss_btn.setToolTip("Leave this file alone and stop offering it. The file "
                                    "itself is not deleted.")
        self.dismiss_btn.clicked.connect(self.dismiss_inbox)
        brow.addWidget(self.dismiss_btn)
        brow.addStretch(1)
        self.check_btn = _button("Check now")
        self.check_btn.clicked.connect(self.refresh_inbox)
        brow.addWidget(self.check_btn)
        self.folder_btn = _button("Choose inbox folder…")
        self.folder_btn.clicked.connect(self.choose_inbox)
        brow.addWidget(self.folder_btn)
        bc.addLayout(brow)
        self.col.addWidget(box)

        # -- import
        imp = _card(theme)
        ic = QVBoxLayout(imp)
        ic.setContentsMargins(S4, S3, S4, S3)
        ic.addWidget(label("Import a file by hand", theme, "section"))
        ic.addWidget(label(
            "For a file that is not in the inbox folder, for example one you emailed "
            "to yourself and saved. You see every entry before anything is added.",
            theme, "meta", wrap=True))
        br = QHBoxLayout()
        self.choose_btn = _button("Choose the file from the phone…", primary=True)
        self.choose_btn.clicked.connect(self.choose_file)
        br.addWidget(self.choose_btn)
        br.addStretch(1)
        ic.addLayout(br)
        self.col.addWidget(imp)

        # -- undo: take the last import back out, to fix it and import again
        self.undo_card = _card(theme)
        uc = QHBoxLayout(self.undo_card)
        uc.setContentsMargins(S4, S2, S4, S2)
        self.undo_label = label("", theme, "meta", wrap=True)
        uc.addWidget(self.undo_label, 1)
        self.undo_btn = _button("Undo last import")
        self.undo_btn.setToolTip("Removes what that import added (kept in the audit log), "
                                 "so you can import the file again, fixed")
        self.undo_btn.clicked.connect(lambda _f=False: self.undo_last())
        uc.addWidget(self.undo_btn)
        self.col.addWidget(self.undo_card)

        # -- preview (filled after a file is read)
        self.preview = _card(theme)
        self.pv = QVBoxLayout(self.preview)
        self.pv.setContentsMargins(S4, S3, S4, S3)
        self.pv.setSpacing(S1)
        self.preview.hide()
        self.col.addWidget(self.preview)

        # -- set up
        st = _card(theme)
        sc = QVBoxLayout(st)
        sc.setContentsMargins(S4, S3, S4, S3)
        sc.addWidget(label("Set up the phone", theme, "section"))
        sc.addWidget(label(
            "Makes a locked file with your current medications and your own and "
            "recent foods, so you can tap them on the phone. On the phone, open "
            "Send to PC, then Load from PC. Make a new one after you change "
            "medications here.", theme, "meta", wrap=True))
        sr = QHBoxLayout()
        self.setup_btn = _button("Make a file for the phone…")
        self.setup_btn.clicked.connect(self.choose_setup)
        sr.addWidget(self.setup_btn)
        sr.addStretch(1)
        sc.addLayout(sr)
        self.col.addWidget(st)

        # -- how to install
        hw = _card(theme)
        hc = QVBoxLayout(hw)
        hc.setContentsMargins(S4, S3, S4, S3)
        hc.addWidget(label("Putting the app on your phone", theme, "section"))
        hc.addWidget(label(
            "iPhone: open the app's web address in Safari, tap Share, then Add to "
            "Home Screen.\n"
            "Android: open the address in Chrome, tap ⋮ (top right), then Add to Home "
            "screen or Install app.\n"
            "Then open it from the Home Screen and set a passphrase on Send to PC. "
            "After that it works with no signal. Your entries stay on the phone "
            "until you send them here. Never remove the app to update it: that "
            "deletes the entries on the phone.", theme, "meta", wrap=True))
        self.col.addWidget(hw)
        self.col.addStretch(1)
        self.refresh_inbox()
        self.refresh_undo()

    # -- undo -----------------------------------------------------------
    def refresh_undo(self):
        self.last_batch = PS.last_import(self.con)
        if not self.last_batch:
            self.undo_card.hide()
            return None
        n = len(self.last_batch["events"])
        when = self.last_batch["at"] or ""
        try:
            from datetime import datetime as _dt
            when = (_dt.fromisoformat(when.replace("Z", "+00:00")).astimezone()
                    .strftime("%a %d %b %H:%M"))
        except ValueError:
            pass
        self.undo_label.setText(
            f"Last import from the phone: {n} {'entry' if n == 1 else 'entries'}, {when}. "
            "Wrong? Undo it, fix it, and import again.")
        self.undo_card.show()
        return self.last_batch

    def undo_last(self, confirm: bool = True) -> dict | None:
        batch = self.last_batch or PS.last_import(self.con)
        if not batch:
            return None
        n = len(batch["events"])
        if confirm and QMessageBox.question(
                self, "Undo the last import?",
                f"This removes the {n} {'entry' if n == 1 else 'entries'} the last import "
                "added. They stay in the audit log. You can then import the same file "
                "again and fix it first.") != QMessageBox.Yes:
            return None
        res = PS.undo_import(self.con, batch)
        IN.forget_import(batch["batch"])
        self.refresh_inbox()
        self.refresh_undo()
        self.say(f"Import undone: {res['removed']} removed · the file can be imported again")
        if self.after_import:
            self.after_import()
        return res

    # -- editing what was said -------------------------------------------
    def _said_entry(self, say_id: str):
        for e in (self.payload or {}).get("entries", []):
            if str(e.get("id")) == say_id and e.get("type") == "say":
                return e
        return None

    def edit_said(self, say_id: str, new_text: str | None = None):
        """Fix the words of a spoken note (what the phone misheard, a missing
        comma) and read it again. Only this PC's copy changes."""
        entry = self._said_entry(say_id)
        if entry is None:
            return None
        old = (entry.get("data") or {}).get("text", "")
        if new_text is None:
            new_text, ok = QInputDialog.getMultiLineText(
                self, "Change the words",
                "Fix what the phone heard. Commas between foods help, for example:\n"
                "“salad with 1 hard boiled egg, 2 oz lettuce, 1 tbsp Russian dressing”",
                old)
            if not ok:
                return None
        new_text = (new_text or "").strip()
        if not new_text or new_text == old:
            return self.changes
        entry["data"] = dict(entry.get("data") or {}, text=new_text)
        self.changes = PS.plan(self.con, self.payload)
        self._draw_preview()
        self.say("Read again with your changes · nothing saved yet")
        return self.changes

    # -- inbox ----------------------------------------------------------
    def refresh_inbox(self) -> list:
        root = IN.folder()
        self.inbox_found = IN.scan(root)
        if root is None:
            self.inbox_where.setText(
                "Choose the folder your phone's files arrive in, and the app will "
                "notice new ones by itself: your Google Drive or OneDrive folder on "
                "this PC, or Downloads if you send with Quick Share.")
        else:
            self.inbox_where.setText(f"Watching {root}")
        self.inbox_status.setText(IN.status_text(self.inbox_found, root))
        self.review_btn.setVisible(bool(self.inbox_found))
        self.dismiss_btn.setVisible(bool(self.inbox_found))
        self.check_btn.setVisible(root is not None)
        self.folder_btn.setText("Change folder…" if root else "Choose inbox folder…")
        return self.inbox_found

    def choose_inbox(self):
        start = str(IN.folder() or Path.home())
        path = QFileDialog.getExistingDirectory(self, "Folder your phone's files arrive in",
                                                start)
        if path:
            self.set_inbox(path)

    def set_inbox(self, path) -> list:
        IN.set_folder(path)
        found = self.refresh_inbox()
        self.say(f"Inbox folder set · {IN.status_text(found, Path(path))}")
        if self.after_import:
            self.after_import()          # the rail badge follows the inbox too
        return found

    def _ask_passphrase(self):
        pw, ok = QInputDialog.getText(self, "Passphrase",
                                      "The passphrase you set on the phone:",
                                      QLineEdit.Password)
        return pw if ok else None

    def review_inbox(self, passphrase: str | None = None):
        """Open the newest new file. Every phone file holds the phone's whole
        history, so the older new ones are covered by it and are marked done
        together with it."""
        if not self.inbox_found and not self.refresh_inbox():
            return None
        newest = self.inbox_found[0]
        if passphrase is None:
            passphrase = self._ask_passphrase()
            if passphrase is None:
                return None
        try:
            self.load(newest.path, passphrase)
        except PS.SyncError as exc:
            QMessageBox.warning(self, "Could not open the file", str(exc))
            return None
        self.inbox_review = [f.sha for f in self.inbox_found]
        if not any(c.action in ("add", "update", "delete") for c in self.changes):
            IN.mark_done(self.inbox_review)
            self.inbox_review = []
            self.refresh_inbox()
            self.say("Nothing new in the phone's file: it is all here already. "
                     "Marked as done.")
            if self.after_import:
                self.after_import()
        return self.changes

    def dismiss_inbox(self):
        if not self.inbox_found:
            return
        IN.mark_done([self.inbox_found[0].sha])
        self.refresh_inbox()
        self.say("That file will not be offered again. It was not deleted.")
        if self.after_import:
            self.after_import()

    # -- import ---------------------------------------------------------
    def choose_file(self):
        path, _f = QFileDialog.getOpenFileName(
            self, "Choose the file from the phone", str(IN.folder() or Path.home()),
            "Phone files (*.lhp *.lhp.txt *.txt);;All files (*)")
        if not path:
            return
        pw = self._ask_passphrase()
        if pw is None:
            return
        try:
            self.load(path, pw)
        except PS.SyncError as exc:
            QMessageBox.warning(self, "Could not open the file", str(exc))
            return
        self.inbox_review = []

    def load(self, path, passphrase: str) -> list[PS.Change]:
        self.payload = PS.read_export(path, passphrase)
        self.changes = PS.plan(self.con, self.payload)
        try:
            self.loaded_sha = IN.sha_of(path)
        except OSError:
            self.loaded_sha = None
        self._draw_preview()
        return self.changes

    def _clear_preview(self):
        while self.pv.count():
            item = self.pv.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                lay = item.layout()
                while lay.count():
                    sub = lay.takeAt(0).widget()
                    if sub is not None:
                        sub.deleteLater()
        self.rows = []

    def _draw_preview(self):
        self._clear_preview()
        t = self.theme
        n = {a: sum(c.action == a for c in self.changes) for a in ACTION_TEXT}
        self.pv.addWidget(label("From the phone", t, "section"))
        parts = [f"{n['add']} new", f"{n['update']} changed", f"{n['delete']} deleted"]
        if n["skip"]:
            parts.append(f"{n['skip']} already here")
        if n["cannot"]:
            parts.append(f"{n['cannot']} cannot be imported")
        said = any(c.entry.get("say_id") for c in self.changes)
        self.pv.addWidget(label(
            ", ".join(parts) + ". Untick anything you do not want."
            + (" Entries read from what you said show the words they came from; amber "
               "lines are guesses to check." if said else ""), t, "meta", wrap=True))
        if not self.changes:
            self.pv.addWidget(label("The file has no entries.", t, "meta"))
        unknown = PS.unknown_medications(self.changes)
        self.meds_card = None
        if unknown:
            self.meds_card = UnknownMedsCard(t, self.con, unknown, self.tz,
                                             self.medications_added)
            self.pv.addWidget(self.meds_card)
        # rows from one spoken note sit together under its words, with a way to
        # fix the words and read them again
        self.said_headers: dict[str, QFrame] = {}
        shown: set[int] = set()
        for ch in self.changes:
            if id(ch) in shown:
                continue
            sid = ch.entry.get("say_id")
            group = [ch]
            if sid:
                group = [c for c in self.changes if c.entry.get("say_id") == sid]
                if sid not in self.said_headers:
                    self.said_headers[sid] = self._said_header(sid)
                    self.pv.addWidget(self.said_headers[sid])
            for c in group:
                shown.add(id(c))
                r = ChangeRow(t, c)
                self.rows.append(r)
                self.pv.addWidget(r)
        bar = QHBoxLayout()
        bar.addStretch(1)
        cancel = _button("Cancel")
        cancel.clicked.connect(self.cancel)
        bar.addWidget(cancel)
        importable = any(c.action in ("add", "update", "delete") for c in self.changes)
        # a file with nothing to import (a medication list once its medications
        # are added, say) can still be marked as dealt with
        self.import_btn = _button("Import" if importable or not self.changes else "Done",
                                  primary=True)
        self.import_btn.clicked.connect(self.do_import)
        self.import_btn.setEnabled(importable or bool(self.changes))
        bar.addWidget(self.import_btn)
        self.pv.addLayout(bar)
        self.preview.show()

    def _said_header(self, say_id: str) -> QFrame:
        t = self.theme
        entry = self._said_entry(say_id) or {}
        fr = QFrame()
        fr.setObjectName("saidHeader")
        fr.setStyleSheet(f"QFrame#saidHeader {{ background:{t.panel_alt}; border-radius:6px; }}"
                         " QLabel { background:transparent; }")
        row = QHBoxLayout(fr)
        row.setContentsMargins(S2, S2, S2, S2)
        text = (entry.get("data") or {}).get("text", "")
        when = f"{entry.get('date', '')} {entry.get('time', '')}".strip()
        lb = label(f"You said ({when}): “{text}”", t, "meta", wrap=True)
        row.addWidget(lb, 1)
        btn = _button("Change the words…")
        btn.setToolTip("Fix what the phone heard, then the PC reads it again. "
                       "Nothing is saved until you press Import.")
        btn.clicked.connect(lambda _f=False, s=say_id: self.edit_said(s))
        row.addWidget(btn, 0, Qt.AlignTop)
        fr.edit_btn = btn
        return fr

    def medications_added(self, names: list[tuple[str, str]]):
        """Read the file again now those medications are on file, and tick
        their doses: adding the medication was the person saying yes to them."""
        self.changes = PS.plan(self.con, self.payload)
        wanted = {n.lower() for pair in names for n in pair}
        for c in self.changes:
            name = ((c.entry.get("data") or {}).get("name") or "").lower()
            if c.entry.get("type") == "dose" and c.action == "add" and name in wanted \
                    and c.problem.startswith("not imported before"):
                c.selected, c.problem = True, ""
        self._draw_preview()
        shown = ", ".join(real for _h, real in names)
        self.say(f"Added to your medications: {shown} · now press Import for the doses")

    def cancel(self):
        self.payload, self.changes = None, []
        self.inbox_review, self.loaded_sha = [], None      # still offered next time
        self._clear_preview()
        self.preview.hide()
        self.say("Nothing imported")

    def do_import(self) -> dict:
        res = PS.apply(self.con, self.changes, device=str(self.payload.get("device", "")))
        done = []
        for key, word in (("added", "added"), ("updated", "updated"), ("deleted", "removed")):
            if res[key]:
                done.append(f"{res[key]} {word}")
        msg = "From the phone: " + (", ".join(done) if done else "nothing changed")
        if res["failed"]:
            msg += f" · {res['failed']} could not be imported"
            QMessageBox.warning(self, "Some entries were not imported",
                                "\n".join(res["problems"][:12]))
        # this file, and any older inbox files it covers, are now dealt with
        covered = self.inbox_review + [self.loaded_sha]
        IN.mark_done(covered)
        if res["added"] or res["updated"]:
            IN.remember_import(res["batch"], covered)    # undo offers the file again
        self.inbox_review, self.loaded_sha = [], None
        self.payload, self.changes = None, []
        self._clear_preview()
        self.preview.hide()
        self.refresh_inbox()
        self.refresh_undo()
        self.say(msg)
        if self.after_import:
            self.after_import()
        return res

    # -- set up ---------------------------------------------------------
    def choose_setup(self):
        pw, ok = QInputDialog.getText(self, "Passphrase",
                                      "The passphrase you use on the phone:",
                                      QLineEdit.Password)
        if not ok or not pw:
            return
        if len(pw) < 6:
            QMessageBox.warning(self, "Passphrase too short",
                                "The phone uses a passphrase of at least 6 characters.")
            return
        path, _f = QFileDialog.getSaveFileName(
            self, "Save the file for the phone", str(Path.home() / "lor-pc-setup.lhp"),
            "Phone files (*.lhp)")
        if not path:
            return
        self.make_setup(path, pw)

    def make_setup(self, path, passphrase: str) -> dict:
        res = PS.write_setup(self.con, path, passphrase, self.tz)
        self.say(f"Saved {Path(path).name} with {res['meds']} medications and "
                 f"{res['foods']} foods · put it where the phone can open it")
        return res


def phone_inspector(theme: Theme, con) -> Inspector:
    ins = Inspector(theme)
    ins.section("Phone")
    n = con.execute("""select count(distinct source_ref) from provenance
                       where source_ref like 'phone:%'""").fetchone()[0]
    ins.add_text(f"{n} entries have come from the phone so far." if n else
                 "Nothing has come from the phone yet.", "meta", wrap=True)
    ins.add_text("Files from the phone are locked with your passphrase. The app "
                 "never connects to the phone or the internet: the file is the only "
                 "way entries move.", wrap=True)
    ins.col.addStretch(1)
    return ins
