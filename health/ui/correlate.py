"""Patterns screen: food → symptom association, with its uncertainty visible.

The chart is a rendered PNG from health/reporting/charts.py rather than a live
matplotlib canvas: identical output on screen and in a printed report, and no
interactive backend to misbehave headless.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from .shell import card, label, rule_line
from .theme import S1, S2, S3, S4, S5, Theme

LEVEL_LABEL = {
    "repeated_association": ("repeats", "danger_ink"),
    "possible_association": ("possible", "amber_ink"),
    "no_clear_pattern": ("no pattern", "ink3"),
    "insufficient_data": ("too few days", "ink3"),
}


class PairRow(QFrame):
    def __init__(self, theme: Theme, result):
        super().__init__()
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(S3, S2, S3, S2)
        row.setSpacing(S3)

        name = label(f"{result.food} → {result.symptom}", theme, "meta")
        name.setMinimumWidth(210)
        row.addWidget(name, 1)

        counts = label(f"{result.exposed_with}/{result.exposed_days} vs "
                       f"{result.unexposed_with}/{result.unexposed_days}",
                       theme, "tiny")
        counts.setMinimumWidth(86)
        row.addWidget(counts)

        rd = label(f"{result.risk_diff:+.2f}", theme, "meta")
        rd.setStyleSheet(f"color:{theme.ink}; font-weight:bold;")
        rd.setMinimumWidth(46)
        row.addWidget(rd)

        ci = label(f"{result.ci_low:+.2f} … {result.ci_high:+.2f}", theme, "tiny")
        ci.setMinimumWidth(96)
        row.addWidget(ci)

        q = "—" if result.q_value is None else f"q {result.q_value:.3f}"
        row.addWidget(label(q, theme, "tiny"))

        text, colour_attr = LEVEL_LABEL.get(result.level, (result.level, "ink3"))
        tag = label(text, theme, "tiny")
        tag.setStyleSheet(f"color:{getattr(theme, colour_attr)}; font-weight:bold;")
        tag.setMinimumWidth(74)
        row.addWidget(tag)


class PatternView(QWidget):
    def __init__(self, theme: Theme, results, cover: dict, ribbon: dict,
                 candidates, scan_meta: dict, on_save=None):
        super().__init__()
        self.theme = theme
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(S4, S3, S4, S4)
        col.setSpacing(S3)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # --- save / print -------------------------------------------------
        bar = QHBoxLayout()
        bar.addWidget(label("Save these results as a PDF to print or share, "
                            "or as a picture of the charts.", theme, "tiny"), 1)
        self.save_btn = QPushButton("Save or print…")
        self.save_btn.setObjectName("ghost")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.setToolTip("Save a PDF (open it to print) or a PNG picture")
        self.save_btn.setEnabled(on_save is not None)
        if on_save is not None:
            self.save_btn.clicked.connect(on_save)
        bar.addWidget(self.save_btn)
        col.addLayout(bar)

        # --- method banner: the denominator is the argument ----------------
        banner = self._banner(scan_meta, candidates)
        col.addWidget(banner)

        # --- forest plot ---------------------------------------------------
        col.addWidget(label("Did a symptom follow a food more often? Every pair checked", theme, "section"))
        chart_card = card(theme)
        cc = QVBoxLayout(chart_card)
        cc.setContentsMargins(S2, S2, S2, S2)
        pix = QPixmap(cover["path"])
        img = QLabel()
        img.setPixmap(pix.scaledToWidth(676, Qt.SmoothTransformation))
        cc.addWidget(img)
        col.addWidget(chart_card)

        # --- one pair, day by day -------------------------------------------
        col.addWidget(label("The strongest pair, day by day", theme, "section"))
        rib_card = card(theme)
        rc = QVBoxLayout(rib_card)
        rc.setContentsMargins(S2, S2, S2, S2)
        rpix = QPixmap(ribbon["path"])
        rimg = QLabel()
        rimg.setPixmap(rpix.scaledToWidth(676, Qt.SmoothTransformation))
        rc.addWidget(rimg)
        col.addWidget(rib_card)

        # --- table ----------------------------------------------------------
        col.addWidget(label("Every pair, strongest evidence first", theme, "section"))
        head = QHBoxLayout()
        head.setContentsMargins(S3, 0, S3, 0)
        for text, width in (("pair", None), ("symptom days", 86),
                            ("risk diff", 46), ("95% CI", 96), ("FDR", 64)):
            lb = label(text, theme, "tiny")
            if width:
                lb.setMinimumWidth(width)
            head.addWidget(lb, 1 if width is None else 0)
        col.addLayout(head)
        for r in results:
            col.addWidget(PairRow(theme, r))

        col.addSpacing(S2)
        col.addWidget(rule_line(theme))
        foot = label(
            "Every pair tested is shown, including the ones that found nothing — "
            "the count matters as much as any single result. Not a medical "
            "assessment.", theme, "tiny")
        foot.setWordWrap(True)
        col.addWidget(foot)
        col.addStretch(1)

    def _banner(self, meta: dict, candidates) -> QFrame:
        t = self.theme
        fr = QFrame()
        fr.setObjectName("dashedCard")
        col = QVBoxLayout(fr)
        col.setContentsMargins(S3, S2, S3, S2)
        col.setSpacing(S1)
        head = label(
            f"{meta['logged_days']} of {meta['total_days']} days logged "
            f"({meta['coverage_pct']:.0f}% coverage) · "
            f"{meta['pairs']} pairs tested · {len(candidates.foods)} foods × "
            f"{len(candidates.symptoms)} symptoms", t, "meta")
        head.setStyleSheet(f"color:{t.ink}; font-weight:bold;")
        col.addWidget(head)
        note = label(
            "A bar to the right of the dashed line means the symptom came more often "
            "on days with that food. Red bars are the ones unlikely to be chance. Days "
            "with nothing logged are left out. This shows what went together in your "
            "records, not what caused what.", t, "tiny")
        note.setWordWrap(True)
        col.addWidget(note)
        return fr


class PatternsEmpty(QWidget):
    """Shown when there is not enough logged yet to compare anything. Says
    what is needed and how far along the record is, instead of doing nothing."""

    def __init__(self, theme: Theme, candidates, start: str, end: str,
                 min_food_days: int = 5, min_symptom_events: int = 3):
        super().__init__()
        self.theme = theme
        outer = QVBoxLayout(self)
        outer.setContentsMargins(S5, S4, S5, S4)
        outer.setSpacing(S3)

        box = card(theme)
        col = QVBoxLayout(box)
        col.setContentsMargins(S4, S4, S4, S4)
        col.setSpacing(S2)
        self.title = label("Not enough logged yet to look for patterns", theme, "section")
        col.addWidget(self.title)
        col.addWidget(label(
            "Patterns compares the days you ate a food with the days you did not, "
            "and checks whether a symptom followed more often. It looks at the last "
            f"8 weeks ({start} to {end}) and needs two things before it can draw "
            "its charts:", theme, "meta", wrap=True))

        foods_ok = bool(candidates.foods)
        syms_ok = bool(candidates.symptoms)
        self.food_line = label(
            f"{'✓' if foods_ok else '○'}  At least one food logged on "
            f"{min_food_days} or more different days", theme, "base", wrap=True)
        col.addWidget(self.food_line)
        col.addWidget(label(self._progress(
            candidates.foods, candidates.food_days, candidates.skipped_foods,
            "day", "No meals logged in this period yet."), theme, "tiny", wrap=True))
        self.symptom_line = label(
            f"{'✓' if syms_ok else '○'}  At least one symptom recorded "
            f"{min_symptom_events} or more times", theme, "base", wrap=True)
        col.addWidget(self.symptom_line)
        col.addWidget(label(self._progress(
            candidates.symptoms, candidates.symptom_counts, candidates.skipped_symptoms,
            "time", "No symptoms recorded in this period yet."), theme, "tiny", wrap=True))

        col.addSpacing(S1)
        col.addWidget(label(
            "Keep logging meals with Quick add and symptoms on the Symptoms screen. "
            "The charts appear here by themselves once both lines are ticked.",
            theme, "meta", wrap=True))
        outer.addWidget(box)
        outer.addStretch(1)

    @staticmethod
    def _progress(ready, ready_counts, skipped, unit, none_text) -> str:
        parts = [f"{name}: {ready_counts.get(name, 0)} {unit}s" for name in ready[:4]]
        parts += [f"{name}: {n} {unit}{'' if n == 1 else 's'}" for name, n in skipped[:4]]
        return "So far: " + ", ".join(parts[:5]) if parts else none_text
