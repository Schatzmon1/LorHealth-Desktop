"""Application shell: rail, top bar, content area, inspector, status strip."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from . import shortcuts as SC
from .chips import Chip
from .theme import (DEF_H, DEF_W, INSPECTOR_W, RAIL_W, S1, S2, S3, S4, S5, TOPBAR_H,
                    STATUS_H, Theme)

#: the rail, top to bottom: (group title, [(key, text), ...]). One list — every
#: screen that exists has a button here, and the button for the screen on show
#: is the highlighted one.
NAV_GROUPS = [
    ("", [("day", "My day"), ("quick", "Quick add"), ("timeline", "Timeline")]),
    ("Track", [("meds", "Medications"), ("symptoms", "Symptoms"),
               ("records", "Readings & documents"), ("activity", "Activity"),
               ("sleep", "Sleep"), ("repro", "Reproductive health"),
               ("clinical", "Health history")]),
    ("Review & share", [("review", "To review"), ("reports", "Reports"),
                        ("patterns", "Patterns"), ("phone", "Phone"),
                        ("dictation", "Dictated notes"), ("people", "People")]),
]
DESTINATIONS = [(key, text, "") for _g, items in NAV_GROUPS for key, text in items]
BUILT_DESTINATIONS = {key for key, _t, _i in DESTINATIONS}
NOT_BUILT_TIP: dict[str, str] = {}
MODULES: list = []


def _sentence(text: str) -> str:
    """Headings arrive in capitals from older call sites; show them in sentence case."""
    if text and text.upper() == text and any(c.isalpha() for c in text):
        return text[:1] + text[1:].lower()
    return text


def label(text: str, theme: Theme, cls: str = "base", wrap=False) -> QLabel:
    if cls == "section":
        text = _sentence(text)
    lb = QLabel(text)
    lb.setObjectName(cls)
    if wrap:
        lb.setWordWrap(True)
    f = lb.font()
    if cls == "screen":
        f.setPixelSize(theme.t_screen)
        f.setWeight(QFont.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, -0.3)
    elif cls == "section":
        f.setPixelSize(theme.t_base + 1)
        f.setWeight(QFont.DemiBold)
    elif cls == "paneltitle":
        f.setPixelSize(theme.t_section)
        f.setWeight(QFont.DemiBold)
    elif cls == "meta":
        f.setPixelSize(theme.t_meta)
    elif cls == "tiny":
        f.setPixelSize(theme.t_chip)
    elif cls == "nav":
        f.setPixelSize(theme.t_base)
    elif cls == "railhead":
        f.setPixelSize(11)
        f.setWeight(QFont.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
    elif cls in ("value", "numeral"):
        f.setPixelSize(theme.t_numeral)
        f.setWeight(QFont.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, -0.6)
    elif cls == "wordmark":
        f.setPixelSize(17)
        f.setWeight(QFont.Bold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, -0.2)
    lb.setFont(f)
    return lb


def card(theme: Theme, dashed=False, name="card") -> QFrame:
    fr = QFrame()
    fr.setObjectName("dashedCard" if dashed else name)
    return fr


def pill(text: str, theme: Theme, tone: str = "neutral") -> QLabel:
    """A small rounded status tag. tone: neutral | ok | warn | danger | accent."""
    ink, bg = {
        "ok": (theme.ok_ink, theme.ok_bg),
        "warn": (theme.amber_ink, theme.amber_bg),
        "danger": (theme.danger_ink, theme.danger_bg),
        "accent": (theme.accent, theme.accent_soft),
    }.get(tone, (theme.chip_ink, theme.chip_bg))
    lb = QLabel(text)
    lb.setObjectName("pill")
    lb.setStyleSheet(f"color:{ink}; background:{bg}; border:0px; border-radius:9px;"
                     f" padding:3px 10px; min-height:14px;"
                     f" font-size:{theme.t_chip}px; font-weight:600;")
    return lb


def rule_line(theme: Theme) -> QFrame:
    ln = QFrame()
    ln.setFixedHeight(1)
    ln.setStyleSheet(f"background:{theme.rule2}; border:0;")
    return ln


def build_qss(t: Theme) -> str:
    r, rs = t.radius, t.radius_s
    from .theme import arrow_icons
    arrows = arrow_icons(t)
    return f"""
    QComboBox::drop-down, QDateEdit::drop-down {{ border: 0px; width: 24px; }}
    QComboBox::down-arrow, QDateEdit::down-arrow {{ image: url({arrows['down']});
        width: 14px; height: 14px; }}
    QSpinBox::up-button, QDoubleSpinBox::up-button, QTimeEdit::up-button {{
        border: 0px; width: 20px; subcontrol-position: top right; }}
    QSpinBox::down-button, QDoubleSpinBox::down-button, QTimeEdit::down-button {{
        border: 0px; width: 20px; subcontrol-position: bottom right; }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow, QTimeEdit::up-arrow {{
        image: url({arrows['up']}); width: 12px; height: 12px; }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QTimeEdit::down-arrow {{
        image: url({arrows['down']}); width: 12px; height: 12px; }}
    QTableView {{ background: {t.panel}; border: 1px solid {t.rule2};
                 border-radius: {r}px; }}
    QHeaderView {{ background: {t.panel}; border: 0px; }}
    QTableCornerButton::section {{ background: {t.panel}; border: 0px; }}
    QCalendarWidget QWidget {{ background: {t.panel}; color: {t.ink}; }}
    QWidget {{ background: {t.bg}; color: {t.ink};
              font-family: {t.font_family}; font-size: {t.t_base}px; }}
    QLabel {{ background: transparent; }}
    QLabel#screen {{ color: {t.ink}; font-size: {t.t_screen}px; font-weight: 600; }}
    QLabel#section {{ color: {t.ink}; font-size: {t.t_base + 1}px; font-weight: 600; }}
    QLabel#paneltitle {{ color: {t.ink}; font-size: {t.t_section}px; font-weight: 600; }}
    QLabel#meta {{ color: {t.ink2}; font-size: {t.t_meta}px; }}
    QLabel#tiny {{ color: {t.ink3}; font-size: {t.t_chip}px; }}
    QLabel#value {{ color: {t.ink}; font-size: {t.t_numeral}px; font-weight: 600; }}
    QLabel#numeral {{ color: {t.ink}; font-size: {t.t_numeral}px; font-weight: 600; }}
    QLabel#dashvalue {{ color: {t.ink3}; font-size: {t.t_numeral}px; }}
    QLabel#wordmark {{ font-size: 17px; font-weight: 700; }}
    QLabel#railhead {{ font-size: 11px; font-weight: 600; }}
    QLabel#nav {{ font-size: {t.t_base}px; }}
    QFrame#card {{ background: {t.panel}; border: 1px solid {t.rule2};
                  border-radius: {r}px; }}
    QFrame#dashedCard {{ background: {t.panel_alt}; border: 1px solid {t.rule2};
                        border-radius: {r}px; }}
    QFrame#rail {{ background: {t.rail}; border: 0px; }}
    QFrame#rail QLabel {{ color: {t.rail_ink2}; }}
    QFrame#rail QLabel#wordmark {{ color: {t.rail_ink}; }}
    QFrame#rail QLabel#railhead {{ color: {t.rail_ink3}; }}
    QFrame#rail QLabel#tiny {{ color: {t.rail_ink3}; }}
    QFrame#topbar {{ background: {t.bg}; border: 0px; }}
    QFrame#inspector {{ background: {t.bg}; border: 0px; }}
    QFrame#status {{ background: {t.bg}; border: 0px; border-top: 1px solid {t.rule2}; }}
    QPushButton#nav {{ text-align: left; padding: 6px 8px; border: 0px;
                      border-radius: {rs}px; background: transparent; }}
    QPushButton#nav QLabel {{ color: {t.rail_ink2}; }}
    QPushButton#nav:hover {{ background: {t.rail_hover}; }}
    QPushButton#nav[active="true"] {{ background: {t.rail_active}; }}
    QPushButton#ghost {{ border: 1px solid {t.rule}; border-radius: {rs}px;
                         padding: 6px 12px; background: {t.panel}; color: {t.ink}; }}
    QPushButton#ghost:hover {{ border-color: {t.accent}; color: {t.accent}; }}
    QPushButton#tiny {{ border: 1px solid {t.rule}; border-radius: {rs}px;
                        padding: 4px 10px; background: {t.panel}; color: {t.ink2};
                        font-size: {t.t_meta}px; }}
    QPushButton#tiny:hover {{ border-color: {t.accent}; color: {t.accent}; }}
    QPushButton#tiny:disabled {{ color: {t.ink3}; background: {t.panel_alt};
                                border-color: {t.rule2}; }}
    QPushButton#primary {{ border: 1px solid {t.accent}; border-radius: {rs}px;
                           padding: 6px 16px; background: {t.accent};
                           color: {t.on_accent}; font-weight: 600; }}
    QPushButton#primary:hover {{ background: {t.accent_hover};
                                 border-color: {t.accent_hover}; }}
    QPushButton#primary:disabled {{ background: {t.fill}; color: {t.ink3};
                                    border-color: {t.fill}; }}
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit {{
        background: {t.panel}; color: {t.ink}; border: 1px solid {t.rule};
        border-radius: {rs}px; padding: 5px 8px; min-height: 20px;
        selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
    QDateEdit:focus, QTimeEdit:focus {{ border-color: {t.accent}; }}
    QComboBox QAbstractItemView {{ background: {t.panel}; color: {t.ink};
        border: 1px solid {t.rule}; selection-background-color: {t.accent_soft};
        selection-color: {t.ink}; }}
    QCheckBox {{ background: transparent; spacing: 8px; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {t.ink3};
                           border-radius: 4px; background: {t.panel}; }}
    QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent};
                                   image: url({arrows['check']}); }}
    QScrollArea {{ border: 0px; background: {t.bg}; }}
    QScrollBar:vertical {{ width: 10px; background: transparent; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {t.fill_strong}; border-radius: 3px;
                                  min-height: 32px; }}
    QScrollBar::handle:vertical:hover {{ background: {t.ink3}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QToolTip {{ background: {t.ink}; color: {t.bg}; border: 0px; padding: 4px 8px; }}
    """


class NavButton(QPushButton):
    def __init__(self, key: str, text: str, index: str, theme: Theme, badge: int = 0):
        super().__init__()
        self.setObjectName("nav")
        self.key = key
        self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(S2, 0, S2, 0)
        row.setSpacing(S2)
        self.text_label = label(text, theme, "nav")
        row.addWidget(self.text_label)
        row.addStretch(1)
        # a badge that can change: the review queue empties while you use it,
        # so the count is a live claim that has to be updated, not painted once
        self.badge_label = label("", theme, "tiny")
        self.badge_label.setStyleSheet(
            f"color:{theme.amber_ink}; background:{theme.amber_bg};"
            f" border-radius:8px; padding:1px 7px; font-weight:600;")
        self.badge_label.setVisible(False)
        row.addWidget(self.badge_label)
        self.set_badge(badge)
        self.theme = theme
        self.setFixedHeight(36)
        self.set_active(False)

    def set_badge(self, count: int):
        self.badge_label.setText(f"{count}")
        self.badge_label.setVisible(bool(count))
        self.setToolTip(f"{count} item(s) awaiting your confirmation" if count else "")

    def set_active(self, on: bool):
        self.setProperty("active", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        t = self.theme
        self.text_label.setStyleSheet(
            f"color:{t.rail_ink if on else t.rail_ink2};"
            f" font-weight:{600 if on else 400};")


class Rail(QFrame):
    destination = Signal(str)

    def __init__(self, theme: Theme, active="day", review_count=0):
        super().__init__()
        self.setObjectName("rail")
        self.theme = theme
        self.backup_dir = None      # the composition root points this at the real dir
        self.setFixedWidth(RAIL_W)
        col = QVBoxLayout(self)
        col.setContentsMargins(S3, S4, S3, S3)
        col.setSpacing(0)

        mark = label("My Health", theme, "wordmark")
        mark.setContentsMargins(S2, 0, 0, 0)
        col.addWidget(mark)
        sub = label("Private, on this computer", theme, "tiny")
        sub.setContentsMargins(S2, 2, 0, S3)
        col.addWidget(sub)

        self.buttons: dict[str, NavButton] = {}
        self.module_buttons: dict[str, QPushButton] = {}
        for title, items in NAV_GROUPS:
            if title:
                head = label(title.upper(), theme, "railhead")
                head.setContentsMargins(S2, S4, 0, S1)
                col.addWidget(head)
            for key, text in items:
                btn = NavButton(key, text, "", theme,
                                badge=review_count if key == "review" else 0)
                btn.clicked.connect(lambda _=False, k=key: self.destination.emit(k))
                col.addWidget(btn)
                col.addSpacing(2)
                self.buttons[key] = btn
        self.set_active(active)
        col.addStretch(1)

        foot_rule = rule_line(theme)
        foot_rule.setStyleSheet(f"background:{theme.rail_rule}; border:0;")
        col.addWidget(foot_rule)
        # no placeholder strings: the lock line is driven by the idle timer,
        # the backup line by the backup directory
        self.lock_label = label("", theme, "tiny")
        self.lock_label.setContentsMargins(0, S1, 0, 0)
        col.addWidget(self.lock_label)
        self.backup_label = label(self.backup_text(), theme, "tiny")
        self.backup_label.setContentsMargins(0, S1, 0, 0)
        col.addWidget(self.backup_label)
        self.offsite_label = label("", theme, "tiny")
        self.offsite_label.setContentsMargins(0, S1, 0, 0)
        col.addWidget(self.offsite_label)
        self.refresh_offsite()


    def backup_text(self) -> str:
        from ..services.maintenance import backup_age_text
        return backup_age_text(self.backup_dir)

    def refresh_backup(self):
        self.backup_label.setText(self.backup_text())

    def refresh_offsite(self):
        """Elide to the rail width; the full sentence goes in the tooltip.

        A fixed-width rail cannot hold every status string, and a truncated
        "Off-machine: same disk · just nc" is a worse lie than an ellipsis.
        """
        from PySide6.QtGui import QFontMetrics
        from ..services.vault import load_config, offsite_status
        text, warn = offsite_status(load_config().get("offsite_path"))
        avail = RAIL_W - 2 * S3
        metrics = QFontMetrics(self.offsite_label.font())
        self.offsite_label.setText(metrics.elidedText(text, Qt.ElideRight, avail))
        self.offsite_label.setToolTip(text)
        colour = self.theme.amber_rule if warn else self.theme.rail_ink3
        self.offsite_label.setStyleSheet(f"color:{colour};")

    def set_lock_text(self, text: str, warn: bool = False):
        self.lock_label.setText(text)
        colour = self.theme.amber_rule if warn else self.theme.rail_ink3
        self.lock_label.setStyleSheet(f"color:{colour};")

    def set_review_count(self, n: int) -> None:
        self.buttons["review"].set_badge(n)

    def set_active(self, key: str):
        if key not in self.buttons:
            return
        self.active_key = key
        for k, btn in self.buttons.items():
            btn.set_active(k == key)


class TopBar(QFrame):
    """Title row. The two chips are buttons: they open what they name."""

    quick_add_requested = Signal()
    search_requested = Signal()

    def __init__(self, theme: Theme, title: str, context: str, right_text: str = "",
                 primary: str = ""):
        super().__init__()
        self.setObjectName("topbar")
        self.setFixedHeight(TOPBAR_H)
        row = QHBoxLayout(self)
        row.setContentsMargins(S5, 0, S5, 0)
        row.setSpacing(S3)
        row.addWidget(label(title, theme, "screen"))
        ctx = label(context, theme, "meta")
        ctx.setContentsMargins(0, 5, 0, 0)
        row.addWidget(ctx)
        row.addStretch(1)
        self.search_btn = QPushButton("Search")
        self.search_btn.setObjectName("ghost")
        self.search_btn.setCursor(Qt.PointingHandCursor)
        self.search_btn.setToolTip(
            f"Find anything you have recorded  ({SC.key_for('search')})")
        self.search_btn.clicked.connect(self.search_requested.emit)
        row.addWidget(self.search_btn)

        self.quick_btn = QPushButton("+  Log food or drink")
        self.quick_btn.setObjectName("primary")
        self.quick_btn.setCursor(Qt.PointingHandCursor)
        self.quick_btn.setToolTip(
            f"Type what you had in plain words  ({SC.key_for('quick_add')})")
        self.quick_btn.clicked.connect(self.quick_add_requested.emit)
        row.addWidget(self.quick_btn)
        #: kept for callers that asked for a primary action: it is the same button
        self.primary_btn = self.quick_btn if primary else None


class StatusStrip(QFrame):
    """Toasts with a time-limited Undo that actually runs a handler."""

    def __init__(self, theme: Theme, message: str = ""):
        super().__init__()
        self.setObjectName("status")
        self.theme = theme
        self.setFixedHeight(STATUS_H)
        row = QHBoxLayout(self)
        row.setContentsMargins(S4, 0, S4, 0)
        row.setSpacing(S2)
        self.message = label(message, theme, "meta")
        # a long message must never widen the window
        self.message.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.message.setMinimumWidth(240)
        row.addWidget(self.message, 1)

        self.undo_btn = QPushButton("Undo")
        self.undo_btn.setObjectName("tiny")
        self.undo_btn.setCursor(Qt.PointingHandCursor)
        self.undo_btn.clicked.connect(self.run_undo)
        self.undo_btn.hide()
        row.addWidget(self.undo_btn)
        row.addWidget(label(SC.hint(), theme, "tiny"))

        self._action = None
        self._seconds = 0
        self.on_undo = None
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    @property
    def pending_undo(self) -> bool:
        return self._action is not None

    def say(self, text: str):
        self._clear_undo()
        self.message.setText(text)

    def say_unless_undo(self, text: str) -> bool:
        """Background news must never erase a live Undo (the user's only way back)."""
        if self._action is not None:
            return False
        self.message.setText(text)
        return True

    def offer_undo(self, action):
        self._action = action
        self._seconds = action.seconds
        self.message.setText(f"{action.label.replace('Undo ', '', 1)} saved")
        self.undo_btn.setText(f"Undo ({self._seconds} s)")
        self.undo_btn.show()
        self._timer.start()

    def run_undo(self):
        if self._action is None:
            return
        action = self._action
        self._clear_undo()
        try:
            text = action.run()
        except Exception as exc:  # a failed undo is reported, never silent
            self.message.setText(f"Undo failed: {exc}")
            return
        self.message.setText(text)
        if self.on_undo is not None:
            self.on_undo()

    def _tick(self):
        self._seconds -= 1
        if self._seconds <= 0:
            self._clear_undo()
            self.message.setText(f"Keyboard help: {SC.key_for('help')}  ·  "
                                 f"Quick add: {SC.key_for('quick_add')}")
            return
        self.undo_btn.setText(f"Undo ({self._seconds} s)")

    def _clear_undo(self):
        self._timer.stop()
        self._action = None
        self.undo_btn.hide()


class Inspector(QFrame):
    """Selection / summary panel. Never holds a primary action."""

    def __init__(self, theme: Theme):
        super().__init__()
        self.setObjectName("inspector")
        self.setFixedWidth(INSPECTOR_W)
        # defaults so a freshly built inspector can be filled before it is
        # attached to the window (set_inspector still overwrites these)
        self.theme = theme
        self.theme_section = theme
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(S3, S3, S3, S3)
        self.col.setSpacing(S1)

    def section(self, title: str):
        lb = label(title.upper(), self.theme_section, "section")
        lb.setContentsMargins(0, S2, 0, S2)
        self.col.addWidget(lb)

    def add_text(self, text: str, cls="tiny", wrap=False):
        # prose in a 320 px panel must wrap or it is silently cut off
        self.col.addWidget(label(text, self.theme, cls, wrap=wrap))

    theme_section: Theme  # set by shell


class MainWindow(QWidget):
    def __init__(self, theme: Theme):
        super().__init__()
        self.theme = theme
        self.setWindowTitle("Personal Health")
        self.resize(DEF_W, DEF_H)
        self.setStyleSheet(build_qss(theme))
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is not None:
            QApplication.instance().installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)
        self.body_layout = body

        self.rail = Rail(theme)
        body.addWidget(self.rail)

        centre = QVBoxLayout()
        centre.setContentsMargins(0, 0, 0, 0)
        centre.setSpacing(0)
        body.addLayout(centre, 1)

        self.topbar: TopBar | None = None
        self.content_holder = QVBoxLayout()
        self.content_holder.setContentsMargins(0, 0, 0, 0)
        self.content_holder.setSpacing(0)
        centre.addLayout(self.content_holder, 1)

        self.status = StatusStrip(theme)
        centre.addWidget(self.status)

        self.inspector: Inspector | None = None

        # hooks the composition root fills in
        self.on_search = None      # '/' or the top-bar chip
        self.on_help = None        # '?' or the status-strip hint
        self.on_close = None       # backup-on-quit
        self.show_close_error = True

    # -- layout ---------------------------------------------------------
    def set_topbar(self, bar: TopBar):
        if self.topbar is not None:
            self.content_holder.removeWidget(self.topbar)
            # removeWidget leaves the widget parented, so it keeps painting at
            # (0,0) until the deferred delete runs; detach it immediately
            self.topbar.setParent(None)
            self.topbar.deleteLater()
        self.topbar = bar
        self.content_holder.insertWidget(0, bar)

    def set_content(self, widget: QWidget):
        """Replace the content area, keeping only the top bar. No widget leaks."""
        while self.content_holder.count() > 1:
            item = self.content_holder.takeAt(1)
            old = item.widget() if item else None
            if old is not None:
                old.setParent(None)
                old.deleteLater()
        self.content_holder.addWidget(widget, 1)

    def set_inspector(self, insp: Inspector):
        if self.inspector is not None:
            self.body_layout.removeWidget(self.inspector)
            self.inspector.setParent(None)
            self.inspector.deleteLater()
        self.inspector = insp
        insp.theme = self.theme
        insp.theme_section = self.theme
        self.body_layout.addWidget(insp)

    # -- overlays -------------------------------------------------------
    def open_overlay(self, attr: str):
        return getattr(self, attr, None)

    def close_overlay(self, attr: str):
        widget = getattr(self, attr, None)
        if widget is None:
            return False
        setattr(self, attr, None)
        widget.dismiss()
        return True

    def close_top_overlay(self) -> bool:
        for attr in ("edit_overlay", "search_palette", "help_sheet", "overlay"):
            if self.close_overlay(attr):
                return True
        return False

    def eventFilter(self, obj, event):
        """Esc closes whatever is open on top, wherever the keyboard focus is.
        A panel only sees Esc when one of its own fields has focus, which is
        not the case after a click on a button or on the backdrop."""
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape
                and isinstance(obj, QWidget) and obj.window() is self
                and self.close_top_overlay()):
            return True
        return super().eventFilter(obj, event)

    # -- keys -----------------------------------------------------------
    def keyPressEvent(self, event):
        """Only sees keys the focused widget ignored — never while typing."""
        key = event.key()
        if key == Qt.Key_Escape and self.close_top_overlay():
            return
        if key == Qt.Key_Slash and self.on_search is not None:
            if not SC.is_typing():
                self.on_search()
                return
        if key == Qt.Key_Question and self.on_help is not None:
            if not SC.is_typing():
                self.on_help()
                return
        super().keyPressEvent(event)

    # -- shutdown -------------------------------------------------------
    def closeEvent(self, event):
        failure = None
        if self.on_close is not None and not getattr(self, "_closing", False):
            self._closing = True
            try:
                self.on_close()
            except Exception as exc:  # a failed backup must not look like a clean quit
                failure = exc
        super().closeEvent(event)
        if failure is not None and self.show_close_error:
            QMessageBox.warning(
                self, "Backup did not complete",
                "The database backup on quit failed, so this session closed "
                f"without one.\n\n{failure}\n\nYour live database is untouched.")
