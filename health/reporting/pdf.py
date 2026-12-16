"""PDF rendering of the report the builder assembled.

The renderer never queries the database: it prints the section list, so a
section the user excluded cannot reappear through a renderer-side query.

Layout follows the "Health Summary" design (Nov 2026): a dark masthead with
headline figures, a numbered index, then numbered sections in a pine / clay /
paper palette. Everything is drawn locally with reportlab and the fonts that are
already on the machine; nothing is fetched. The same file is what the Reports
screen shows on-screen, so the preview and the printout cannot drift apart.
"""
from __future__ import annotations

import io
import json
import os
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)

from ..services.modules import SELECTABLE

DISCLAIMER = (
    "This document was generated locally by the user's own application from records the "
    "user entered or imported. It is a summary, not a clinical opinion, and it has not "
    "been reviewed by a clinician. Values marked † were extracted from a document and "
    "have not been confirmed by the user.")

PAGE_SIZES = {"a4": A4, "letter": LETTER}
ASSOCIATION_LEVEL = {"repeated_association": "repeats", "possible_association": "possible",
                     "no_clear_pattern": "no pattern", "insufficient_data": "too few days"}

# ---------------------------------------------------------------- palette ----
INK = colors.HexColor("#182320")
DEEP = colors.HexColor("#0b2723")
CLAY = colors.HexColor("#b4653a")
SAGE = colors.HexColor("#7c9188")
MUTED = colors.HexColor("#646f6a")
PAPER = colors.HexColor("#fdfbf6")
RULE = colors.HexColor("#ddd7c9")
RULE_SOFT = colors.HexColor("#eae4d7")
NOTE_B = colors.HexColor("#45514b")
EMPTY_RING = colors.HexColor("#c1c9c3")
DOT_OFF = colors.HexColor("#e6e1d4")
MH_TOP = colors.HexColor("#8fa39a")
MH_ACCENT = colors.HexColor("#d8a882")
MH_PERIOD = colors.HexColor("#c2cec8")
MH_TEXT = colors.HexColor("#f4f0e7")
HEAD_GREY = colors.HexColor("#9aa39d")
FOOT_GREY = colors.HexColor("#adb5af")
FOOT_NUM = colors.HexColor("#88938d")
WHITE = colors.white

# ------------------------------------------------------------------ fonts ----
# Windows ships Calibri (the design's Carlito is its metric twin) and Palatino
# Linotype (the design's P052 is a Palatino clone). Other systems fall back to
# the open clones, then to anything readable. No font is ever downloaded.
_WIN = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
_SANS = [
    (_WIN / "calibri.ttf", _WIN / "calibrib.ttf"),
    (_WIN / "segoeui.ttf", _WIN / "segoeuib.ttf"),
    (_WIN / "arial.ttf", _WIN / "arialbd.ttf"),
    (Path("/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf"),
     Path("/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf")),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
     Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
    (Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
     Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")),
]
_SERIF = [
    ("ttf", _WIN / "pala.ttf"),
    ("ttf", _WIN / "georgia.ttf"),
    ("ttf", Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf")),
    ("ttf", Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf")),
]
_fonts: dict | None = None


def fonts() -> dict:
    """Register the report fonts once: {'sans', 'bold', 'serif'} -> font name."""
    global _fonts
    if _fonts is not None:
        return _fonts
    out = {"sans": "Helvetica", "bold": "Helvetica-Bold", "serif": "Times-Roman"}
    for reg, bold in _SANS:
        if reg.exists() and bold.exists():
            try:
                pdfmetrics.registerFont(TTFont("HS-Sans", str(reg)))
                pdfmetrics.registerFont(TTFont("HS-Sans-Bold", str(bold)))
                out["sans"], out["bold"] = "HS-Sans", "HS-Sans-Bold"
                break
            except Exception:
                continue
    for kind, path in _SERIF:
        try:
            if kind == "ttf" and path.exists():
                pdfmetrics.registerFont(TTFont("HS-Serif", str(path)))
                out["serif"] = "HS-Serif"
                break
        except Exception:
            continue
    from reportlab.lib.fonts import addMapping
    for b in (0, 1):
        for i in (0, 1):
            addMapping(out["sans"], b, i, out["bold"] if b else out["sans"])
    _fonts = out
    return out


# ---------------------------------------------------------------- helpers ----
_NUM_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight",
              "nine", "ten"]


def _words(n: int) -> str:
    return _NUM_WORDS[n] if 0 <= n < len(_NUM_WORDS) else f"{n:,}"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return one if n == 1 else (many or one + "s")


def _d(iso) -> date:
    return iso if isinstance(iso, date) else date.fromisoformat(str(iso)[:10])


def fmt_date(iso) -> str:
    """'2026-11-15' -> '15 Nov 2026'."""
    if not iso:
        return ""
    d = _d(iso)
    return f"{d.day} {d.strftime('%b')} {d.year}"


def _span_long(start, end) -> str:
    a, b = _d(start), _d(end)
    if a.year == b.year:
        return f"{a.day} {a.strftime('%B')} — {b.day} {b.strftime('%B')} {b.year}"
    return f"{a.day} {a.strftime('%B')} {a.year} — {b.day} {b.strftime('%B')} {b.year}"


def _span_short(start, end) -> str:
    a, b = _d(start), _d(end)
    if a.year == b.year:
        return f"{a.day} {a.strftime('%b')} – {b.day} {b.strftime('%b')} {b.year}"
    return f"{fmt_date(a)} – {fmt_date(b)}"


def _dose(amount, unit) -> str:
    if amount is None:
        return "-"
    txt = f"{amount:g}"
    return f"{txt} {unit}" if unit else txt


def _value(vnum, vtext) -> str:
    if vnum is None:
        return vtext or ""
    return f"{int(vnum):,}" if float(vnum).is_integer() else f"{vnum:g}"


def _range_text(r) -> str:
    if r["ref_text"]:
        return r["ref_text"]
    if r["ref_low"] is not None and r["ref_high"] is not None:
        return f"{r['ref_low']:g}–{r['ref_high']:g}"
    if r["ref_low"] is not None:
        return f">= {r['ref_low']:g}"
    if r["ref_high"] is not None:
        return f"<= {r['ref_high']:g}"
    return ""


def _hex(c) -> str:
    return "#" + c.hexval()[2:]


def _tracked_width(text, font, size, track) -> float:
    return pdfmetrics.stringWidth(text, font, size) + track * size * max(len(text) - 1, 0)


def _draw_tracked(canv, x, y, text, font, size, track, color, align="left"):
    w = _tracked_width(text, font, size, track)
    if align == "right":
        x -= w
    elif align == "center":
        x -= w / 2
    # letter spacing is graphics state in PDF: scope it, or every later string
    # on the page would inherit it
    canv.saveState()
    t = canv.beginText(x, y)
    t.setFont(font, size)
    t.setCharSpace(track * size)
    t.setFillColor(color)
    t.textOut(text)
    canv.drawText(t)
    canv.restoreState()
    return w


def _fit(text, font, size, width) -> str:
    """Shorten one line of text with an ellipsis so it fits `width`."""
    width += 0.01                       # float slack: an exact fit is a fit
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text + "…"


# -------------------------------------------------------------- flowables ----
class Label(Flowable):
    """Small uppercase, letter-spaced label (the design's table heads)."""

    def __init__(self, text, size=6.8, color=SAGE, bold=True, track=0.1,
                 align="left", leading=1.35):
        super().__init__()
        self.text = text.upper()
        self.size, self.color, self.track = size, color, track
        self.bold, self.align, self.leading = bold, align, leading
        self.lines: list[str] = [self.text]

    def wrap(self, aw, ah):
        f = fonts()["bold" if self.bold else "sans"]
        self._font = f
        lines, cur = [], ""
        for word in self.text.split():
            trial = f"{cur} {word}".strip()
            if cur and _tracked_width(trial, f, self.size, self.track) > aw:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
        self.lines = lines
        self.width = aw
        self.height = self.size * self.leading * len(lines)
        return aw, self.height

    def draw(self):
        y = self.height - self.size
        x = {"left": 0, "right": self.width, "center": self.width / 2}[self.align]
        for line in self.lines:
            _draw_tracked(self.canv, x, y + 0.15 * self.size, line, self._font,
                          self.size, self.track, self.color, self.align)
            y -= self.size * self.leading


class Marked(Flowable):
    """A paragraph with the design's leading dot: hollow = nothing recorded,
    filled clay = something recorded."""

    GAP = 3.9 * mm

    def __init__(self, para, kind):
        super().__init__()
        self.para, self.kind = para, kind

    def wrap(self, aw, ah):
        w, h = self.para.wrap(aw - self.GAP, ah)
        self.width, self.height = aw, h
        return aw, h

    def split(self, aw, ah):
        return []

    def draw(self):
        c = self.canv
        st = self.para.style
        cy = self.height - st.leading + (st.leading - st.fontSize) / 2 + st.fontSize * 0.36
        r = 0.95 * mm
        c.saveState()
        if self.kind == "set":
            c.setFillColor(CLAY)
            c.circle(r, cy, r, stroke=0, fill=1)
        else:
            c.setStrokeColor(EMPTY_RING)
            c.setLineWidth(0.35 * mm)
            c.circle(r, cy, r - 0.17 * mm, stroke=1, fill=0)
        c.restoreState()
        self.para.drawOn(c, self.GAP, 0)


class Masthead(Flowable):
    """Dark title block with the period and up to four headline figures."""

    PAD_X, PAD_T, PAD_B = 8 * mm, 7 * mm, 6 * mm

    def __init__(self, title, period, stats):
        super().__init__()
        self.title, self.period, self.stats = title, period, stats[:4]

    def _label_lines(self, text, width):
        f = fonts()["sans"]
        lines, cur = [], ""
        for word in text.upper().split():
            trial = f"{cur} {word}".strip()
            if cur and _tracked_width(trial, f, 6.3, 0.11) > width:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
        return lines[:3]

    def wrap(self, aw, ah):
        self.width = aw
        col = (aw - 2 * self.PAD_X) / 4 - 4 * mm
        self._labels = [self._label_lines(lbl, col) for _n, _u, lbl in self.stats]
        n_lines = max((len(x) for x in self._labels), default=1)
        self.height = (self.PAD_T + 6.4 + 5 * mm + 30 + 2.5 * mm + 8 + 6
                       + 6 * mm + 3.6 * mm + 15 + 1.6 * mm + n_lines * 6.3 * 1.4
                       + self.PAD_B)
        return aw, self.height

    def draw(self):
        c, F = self.canv, fonts()
        c.saveState()
        c.setFillColor(DEEP)
        c.rect(0, 0, self.width, self.height, stroke=0, fill=1)
        x = self.PAD_X
        y = self.height - self.PAD_T - 6.4 * 0.8
        lead = "Personal health record · local export · "
        w = _draw_tracked(c, x, y, lead.upper(), F["sans"], 6.4, 0.2, MH_TOP)
        _draw_tracked(c, x + w + 0.2 * 6.4, y, "NO DATA LEFT THIS MACHINE", F["bold"],
                      6.4, 0.2, MH_ACCENT)
        y -= 5 * mm + 30 * 0.78
        c.setFillColor(WHITE)
        c.setFont(F["serif"], 30)
        c.drawString(x, y, _fit(self.title, F["serif"], 30, self.width - 2 * x))
        y -= 30 * 0.22 + 2.5 * mm + 8 * 1.05
        _draw_tracked(c, x, y, self.period.upper(), F["sans"], 8, 0.12, MH_PERIOD)
        y -= 6 * mm
        c.setStrokeColor(colors.Color(244 / 255, 240 / 255, 231 / 255, alpha=0.22))
        c.setLineWidth(0.25 * mm)
        c.line(x, y, self.width - x, y)
        y -= 3.6 * mm + 15 * 0.78
        col_w = (self.width - 2 * x) / 4
        for i, (num, unit, _label) in enumerate(self.stats):
            cx = x + i * col_w
            c.setFillColor(WHITE)
            c.setFont(F["serif"], 15)
            c.drawString(cx, y, num)
            nw = pdfmetrics.stringWidth(num, F["serif"], 15)
            if unit:
                c.setFillColor(MH_ACCENT)
                c.setFont(F["sans"], 7)
                c.drawString(cx + nw + 1 * mm, y, unit)
            ly = y - 1.6 * mm - 6.3
            for line in self._labels[i]:
                _draw_tracked(c, cx, ly, line, F["sans"], 6.3, 0.11, MH_TOP)
                ly -= 6.3 * 1.4
        c.restoreState()


class IndexCell(Flowable):
    """One entry of the index strip: number, title (a link) and page."""

    def __init__(self, num, title, anchor, page):
        super().__init__()
        self.num, self.title, self.anchor, self.page = num, title, anchor, page

    def wrap(self, aw, ah):
        self.width, self.height = aw, 9 * 1.3
        return aw, self.height

    def draw(self):
        c, F = self.canv, fonts()
        if not self.num:
            return
        base = 2.6
        w = _draw_tracked(c, 0, base + 1.4, self.num, F["bold"], 6.6, 0.12, CLAY)
        tx = w + 2.2 * mm
        page = str(self.page or "")
        pw = pdfmetrics.stringWidth(page, F["bold"], 6.8)
        c.setFillColor(INK)
        c.setFont(F["serif"], 9)
        c.drawString(tx, base, _fit(self.title, F["serif"], 9, self.width - tx - pw - 2 * mm))
        c.setFillColor(SAGE)
        c.setFont(F["bold"], 6.8)
        c.drawRightString(self.width, base + 0.6 * mm, page)
        c.linkRect("", self.anchor, (0, 0, self.width, self.height), relative=1)


class SectionHead(Flowable):
    """Rule, clay number and serif title; marks the section for the index,
    the running header and the PDF outline."""

    def __init__(self, num, title, anchor):
        super().__init__()
        self.num, self.title, self.anchor = num, title, anchor
        F = fonts()
        self.para = Paragraph(escape(title), ParagraphStyle(
            "sec", fontName=F["serif"], fontSize=13.5, leading=13.5 * 1.2,
            textColor=DEEP))

    def wrap(self, aw, ah):
        self.numw = _tracked_width(self.num, fonts()["bold"], 6.6, 0.16) + 2.4 * mm
        _w, h = self.para.wrap(aw - self.numw, ah)
        self.width = aw
        self.height = 0.5 * mm + 2 * mm + h + 2.6 * mm
        return aw, self.height

    def draw(self):
        c = self.canv
        c.saveState()
        c.setStrokeColor(DEEP)
        c.setLineWidth(0.5 * mm)
        c.line(0, self.height - 0.25 * mm, self.width, self.height - 0.25 * mm)
        top = self.height - 0.5 * mm - 2 * mm
        self.para.drawOn(c, self.numw, 2.6 * mm)
        _draw_tracked(c, 0, top - 13.5 * 0.95 + 2.6, self.num, fonts()["bold"], 6.6,
                      0.16, CLAY)
        c.bookmarkHorizontal(self.anchor, 0, self.height)
        c.addOutlineEntry(self.title.split(" — ")[0], self.anchor, level=0)
        c.restoreState()


class SymptomBoard(Flowable):
    """White card with a clay edge: name, counts and a 0–10 severity bar."""

    def __init__(self, name, last_seen, episodes, mean, peak):
        super().__init__()
        self.name, self.last_seen = name, last_seen
        self.episodes, self.mean, self.peak = episodes, mean, peak

    def wrap(self, aw, ah):
        self.width = aw
        self.height = 3.6 * mm + 14 * 1.1 + 1 * mm + 6.6 * 1.3 + 3 * mm + 1.9 * mm \
            + 1.5 * mm + 2.6 * mm + 4 * mm
        return aw, self.height

    def draw(self):
        c, F = self.canv, fonts()
        W, H = self.width, self.height
        c.saveState()
        c.setFillColor(WHITE)
        c.setStrokeColor(RULE)
        c.setLineWidth(0.2 * mm)
        c.rect(0, 0, W, H, stroke=1, fill=1)
        c.setFillColor(CLAY)
        c.rect(0, 0, 1.4 * mm, H, stroke=0, fill=1)
        left, right = 1.4 * mm + 4.5 * mm, W - 4.5 * mm
        # figures, right-aligned in three columns
        figs = [(f"{self.episodes}", _plural(self.episodes, "episode")),
                (f"{self.mean:.1f}" if self.mean is not None else "not rated",
                 "mean / 10"),
                (f"{self.peak:g}" if self.peak is not None else "–", "peak / 10")]
        fy = H - 3.6 * mm - 14 * 0.95
        col = 25 * mm
        for i, (num, lbl) in enumerate(figs):
            rx = right - (2 - i) * col
            c.setFillColor(INK)
            c.setFont(F["serif"], 11.5)
            c.drawRightString(rx, fy, num)
            _draw_tracked(c, rx, fy - 0.6 * mm - 6.2, lbl.upper(), F["sans"], 6.2, 0.1,
                          SAGE, "right")
        # name and last seen
        name_w = right - 2 * col - 22 * mm - left
        shown = self.name[:1].upper() + self.name[1:]
        c.setFillColor(DEEP)
        c.setFont(F["serif"], 14)
        c.drawString(left, fy, _fit(shown, F["serif"], 14, name_w))
        _draw_tracked(c, left, fy - 1 * mm - 6.6 * 1.1,
                      f"LAST RECORDED {fmt_date(self.last_seen).upper()}",
                      F["sans"], 6.6, 0.12, SAGE)
        # severity bar
        ty = 2.6 * mm + 4 * mm + 1.5 * mm
        th = 1.9 * mm
        bw = right - left
        c.saveState()
        p = c.beginPath()
        p.roundRect(left, ty, bw, th, th / 2)
        c.clipPath(p, stroke=0, fill=0)
        c.linearGradient(left, ty, right, ty,
                         (colors.HexColor("#dbe5df"), colors.HexColor("#e8d6c3"),
                          colors.HexColor("#dcaa8d")), (0, 0.55, 1), extend=False)
        c.restoreState()
        ay = 4 * mm + 0.4 * mm
        c.setFillColor(SAGE)
        c.setFont(F["sans"], 6.1)
        c.drawString(left, ay, "0")
        c.drawRightString(right, ay, "10")
        if self.mean is not None:
            mx = left + bw * max(0.0, min(10.0, float(self.mean))) / 10
            c.setFillColor(DEEP)
            c.rect(mx - 0.35 * mm, ty - 1.5 * mm, 0.7 * mm, 4.9 * mm, stroke=0, fill=1)
            c.setFont(F["bold"], 6.8)
            c.drawCentredString(mx, ty + th + 1.6 * mm + 1.5, f"{self.mean:.1f}")
            tick = f"{self.mean:g}" if float(self.mean).is_integer() else ""
            if tick and 0.06 < (mx - left) / bw < 0.94:
                c.setFillColor(SAGE)
                c.setFont(F["sans"], 6.1)
                c.drawCentredString(mx, ay, tick)
        c.restoreState()


class Chips(Flowable):
    """Bordered tags: name in bold plus a small clay count."""

    PX, PY, GAP = 2.8 * mm, 1.4 * mm, 1.6 * mm

    def __init__(self, items):
        super().__init__()
        self.items = items          # [(name, "1 day"), ...]

    def _layout(self, aw):
        F = fonts()
        x, y, rows = 0.0, 0, []
        for name, tag in self.items:
            nw = pdfmetrics.stringWidth(name, F["bold"], 8)
            tw = _tracked_width(tag.upper(), F["sans"], 6.4, 0.08)
            w = min(self.PX * 2 + nw + 1.4 * mm + tw, aw)
            if x and x + w > aw:
                x, y = 0.0, y + 1
            rows.append((x, y, w, name, tag.upper()))
            x += w + self.GAP
        return rows

    def wrap(self, aw, ah):
        self._rows = self._layout(aw)
        n = (self._rows[-1][1] + 1) if self._rows else 0
        self.ch = 8 + 2 * self.PY
        self.width = aw
        self.height = n * (self.ch + 1.4 * mm)
        return aw, self.height

    def draw(self):
        c, F = self.canv, fonts()
        c.saveState()
        for x, row, w, name, tag in self._rows:
            y = self.height - (row + 1) * (self.ch + 1.4 * mm) + 1.4 * mm
            c.setFillColor(WHITE)
            c.setStrokeColor(RULE)
            c.setLineWidth(0.2 * mm)
            c.rect(x, y, w, self.ch, stroke=1, fill=1)
            c.setFillColor(DEEP)
            c.setFont(F["bold"], 8)
            room = w - 2 * self.PX - 1.4 * mm - _tracked_width(tag, F["sans"], 6.4, 0.08)
            shown = _fit(name, F["bold"], 8, max(room, 5 * mm))
            c.drawString(x + self.PX, y + self.PY + 1.6, shown)
            nx = x + self.PX + pdfmetrics.stringWidth(shown, F["bold"], 8) + 1.4 * mm
            _draw_tracked(c, nx, y + self.PY + 1.6, tag, F["sans"], 6.4, 0.08, CLAY)
        c.restoreState()


class CoverageDots(Flowable):
    """One dot per day of the period; clay where a meal was logged."""

    D, G = 2.05 * mm, 0.72 * mm

    def __init__(self, on: list[bool]):
        super().__init__()
        self.on = on

    def wrap(self, aw, ah):
        self.per_row = max(1, int((aw + self.G) // (self.D + self.G)))
        rows = (len(self.on) + self.per_row - 1) // self.per_row
        self.width, self.height = aw, rows * (self.D + self.G)
        return aw, self.height

    def draw(self):
        c = self.canv
        c.saveState()
        r = self.D / 2
        for i, on in enumerate(self.on):
            row, col = divmod(i, self.per_row)
            cx = col * (self.D + self.G) + r
            cy = self.height - row * (self.D + self.G) - r
            c.setFillColor(CLAY if on else DOT_OFF)
            c.circle(cx, cy, r, stroke=0, fill=1)
        c.restoreState()


class Legend(Flowable):
    """'● 2 days logged · ○ 91 days without a record' on one line."""

    def __init__(self, parts):
        super().__init__()
        self.parts = parts          # [("set"|"empty", text), ...]

    def wrap(self, aw, ah):
        self.width, self.height = aw, 7.2 * 1.4
        return aw, self.height

    def draw(self):
        c, F = self.canv, fonts()
        c.saveState()
        x, y, r = 0.0, 2.2, 0.95 * mm
        for i, (kind, text) in enumerate(self.parts):
            if i:
                c.setFillColor(MUTED)
                c.setFont(F["sans"], 7.2)
                c.drawString(x, y, " · ")
                x += pdfmetrics.stringWidth(" · ", F["sans"], 7.2) + 0.5 * mm
            if kind == "set":
                c.setFillColor(CLAY)
                c.circle(x + r, y + 2.4, r, stroke=0, fill=1)
            else:
                c.setStrokeColor(EMPTY_RING)
                c.setLineWidth(0.35 * mm)
                c.circle(x + r, y + 2.4, r - 0.17 * mm, stroke=1, fill=0)
            x += 2 * r + 2 * mm
            c.setFillColor(MUTED)
            c.setFont(F["sans"], 7.2)
            c.drawString(x, y, text)
            x += pdfmetrics.stringWidth(text, F["sans"], 7.2)
        c.restoreState()


# ----------------------------------------------------------------- styles ----
def _styles() -> dict:
    F = fonts()
    body = ParagraphStyle("body", fontName=F["sans"], fontSize=8.8, leading=8.8 * 1.45,
                          textColor=INK)
    return {
        "body": body,
        "empty": ParagraphStyle("empty", parent=body, textColor=MUTED),
        "note": ParagraphStyle("note", parent=body, fontSize=7.5, leading=7.5 * 1.55,
                               textColor=MUTED, spaceBefore=2 * mm),
        "prov": ParagraphStyle("prov", parent=body, fontSize=7.4, leading=7.4 * 1.6,
                               textColor=MUTED),
        "cell": ParagraphStyle("cell", parent=body, fontSize=8.4, leading=8.4 * 1.3),
        "cell_r": ParagraphStyle("cell_r", parent=body, fontSize=8.4, leading=8.4 * 1.3,
                                 alignment=TA_RIGHT),
        "cell_first": ParagraphStyle("cell_first", parent=body, fontSize=8.2,
                                     leading=8.2 * 1.3, textColor=MUTED),
        "closing": ParagraphStyle("closing", parent=body, fontSize=7.2,
                                  leading=7.2 * 1.55, textColor=MUTED),
    }


def _b(text) -> str:
    return f'<font name="{fonts()["bold"]}" color="{_hex(NOTE_B)}">{text}</font>'


def _val(num, unit="") -> str:
    """Bold figure with a small sage unit, as in the design's data tables."""
    out = f'<font name="{fonts()["bold"]}">{escape(str(num))}</font>'
    if unit:
        out += f' <font size="7" color="{_hex(SAGE)}">{escape(unit)}</font>'
    return out


class _Builder:
    """Turns the report dict into a story of flowables."""

    def __init__(self, report, profile, width, pages=None):
        self.r, self.profile, self.W = report, profile, width
        self.st = _styles()
        self.pages = pages or {}
        self.secs = {s["key"]: s for s in report["sections"]
                     if not (s["key"] == "clinical_history")}
        self.history = next((s for s in report["sections"]
                             if s["key"] == "clinical_history" and "conditions" in s), None)
        self.procedures = next((s for s in report["sections"]
                                if s["key"] == "clinical_history" and "procedures" in s),
                               None)

    # -- tables ---------------------------------------------------------------
    def state_table(self, rows):
        """rows: [(label, kind, html)] where kind is 'empty', 'set' or None."""
        data = []
        for lbl, kind, html in rows:
            para = Paragraph(html, self.st["empty" if kind == "empty" else "body"])
            data.append([Label(lbl), Marked(para, kind) if kind else para])
        t = Table(data, colWidths=[34 * mm, self.W - 34 * mm], hAlign="LEFT")
        t.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (0, -1), 3 * mm),
            ("RIGHTPADDING", (1, 0), (1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 1.9 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1.9 * mm),
            ("TOPPADDING", (0, 0), (0, -1), 1.9 * mm + 1.6),
            ("LINEBELOW", (0, 0), (-1, -1), 0.2 * mm, RULE_SOFT),
        ]))
        return t

    def data_table(self, header, rows, widths, right=()):
        """header: column titles; rows: lists of HTML cells (already escaped)."""
        total = sum(widths)
        widths = [w * self.W / total for w in widths]
        head = [Label(h, size=6.5, align="right" if i in right else "left")
                for i, h in enumerate(header)]
        body = []
        for row in rows:
            cells = []
            for i, cell in enumerate(row):
                style = ("cell_r" if i in right else
                         "cell_first" if i == 0 else "cell")
                cells.append(Paragraph(cell, self.st[style]))
            body.append(cells)
        pad = 2.2 * mm if len(body) <= 15 else 1.3 * mm
        t = Table([head] + body, colWidths=widths, repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, 0), "BOTTOM"),
            ("VALIGN", (0, 1), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2.5 * mm),
            ("RIGHTPADDING", (-1, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, 0), 0),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 1.6 * mm),
            ("TOPPADDING", (0, 1), (-1, -1), pad),
            ("BOTTOMPADDING", (0, 1), (-1, -1), pad),
            ("LINEBELOW", (0, 0), (-1, 0), 0.45 * mm, DEEP),
            ("LINEBELOW", (0, 1), (-1, -1), 0.2 * mm, RULE_SOFT),
        ]))
        return t

    def note(self, html):
        return Paragraph(html, self.st["note"])

    def parts(self, items):
        """items: [(label, kind, html, detail_table_or_None)]: state rows, with a
        full-width table under any row that has detail (tables may span pages)."""
        out, pending = [], []
        for lbl, kind, html, detail in items:
            pending.append((lbl, kind, html))
            if detail is not None:
                out.append(self.state_table(pending))
                out.append(Spacer(1, 1.5 * mm))
                out.append(detail)
                out.append(Spacer(1, 1 * mm))
                pending = []
        if pending:
            out.append(self.state_table(pending))
        return out

    # -- sections -------------------------------------------------------------
    def plan(self):
        """Ordered list of (anchor, short title, full title, builder)."""
        s = self.secs
        plan = []
        clinical = [k for k in ("medications", "labs") if k in s]
        if clinical or self.history:
            bits = []
            if "medications" in s:
                bits.append("medications")
            if self.history:
                bits.append("history")
            if "labs" in s:
                bits.append("results")
            tail = (", ".join(bits[:-1]) + " & " + bits[-1]) if len(bits) > 1 else bits[0]
            plan.append(("clinical", "Clinical record", f"Clinical record — {tail}",
                         self.clinical))
        if "symptoms" in s:
            plan.append(("symptoms", "Symptoms", self.symptoms_title(), self.symptoms))
        if "womens_health" in s:
            plan.append(("womens_health", "Reproductive health", self.repro_title(),
                         self.repro))
        if "nutrition" in s:
            plan.append(("nutrition", "Nutrition", self.nutrition_title(),
                         self.nutrition))
        if "activity" in s or "sleep" in s:
            short = ("Activity & sleep" if "activity" in s and "sleep" in s
                     else "Activity" if "activity" in s else "Sleep")
            plan.append(("activity_sleep", short, self.activity_title(short),
                         self.activity_sleep))
        if "associations" in s:
            plan.append(("associations", "Association analysis",
                         self.associations_title(), self.associations))
        plan.append(("completeness", "Data completeness",
                     "Data completeness — how far this record can be trusted",
                     self.completeness))
        return plan

    def clinical(self):
        s, items = self.secs, []
        p = self.profile or {}
        bits = [escape(str(p.get("display_name") or "Local profile"))]
        if p.get("birth_year"):
            bits.append(f"born {p['birth_year']}")
        if p.get("sex_at_birth"):
            bits.append(escape(str(p["sex_at_birth"])))
        items.append(("Profile", None, " · ".join(bits) + " — held on this device only",
                      None))
        notes = []
        if "medications" in s:
            rows = []
            for m in s["medications"]["rows"]:
                sched = m["schedule_kind"].replace("_", " ")
                if m["times_local_json"]:
                    sched = f"{sched} {' · '.join(json.loads(m['times_local_json']))}"
                rows.append([escape(m["substance_name"]),
                             escape(_dose(m["dose_amount"], m["dose_unit"])),
                             escape(sched), fmt_date(m["starts_on"]),
                             fmt_date(m["ends_on"]) if m["ends_on"] else "current"])
            if rows:
                n = len(rows)
                items.append(("Medications", "set",
                              f'{_val(f"{n} {_plural(n, "regimen")}")} active in this period',
                              self.data_table(["Substance", "Dose", "Schedule", "From", "To"],
                                              rows, [34, 14, 26, 14, 12])))
            else:
                items.append(("Medications", "empty",
                              "No medication regimens in this period", None))
        if self.history:
            rows = []
            for c in self.history["conditions"]:
                rows.append([escape(c["name"] + (" †" if c["verification_status"]
                                                 == "unverified" else "")),
                             fmt_date(c["onset_date"]) if c["onset_date"] else "not recorded",
                             escape(c["status"].replace("_", " ")),
                             escape(f"{c['code_system']} {c['code']}" if c["code"] else ""),
                             "document" if c["document_id"] else "no source"])
            if rows:
                n = len(rows)
                items.append(("Medical history", "set",
                              _val(f"{n} {_plural(n, 'condition')}") + " recorded",
                              self.data_table(["Condition", "Onset", "Status", "Code",
                                               "Source"], rows, [34, 15, 14, 18, 13])))
            else:
                items.append(("Medical history", "empty", "No conditions recorded", None))
            rows = []
            for pr in (self.procedures or {}).get("procedures", []):
                rows.append([fmt_date(pr["local_date"]),
                             escape(pr["name"] + (" †" if pr["verification_status"]
                                                  == "unverified" else "")),
                             escape(pr["category"] or ""), escape(pr["facility"] or ""),
                             escape((pr["findings_text"] or "")[:180])])
            if rows:
                n = len(rows)
                items.append(("Procedures & imaging", "set",
                              _val(f"{n} {_plural(n, 'procedure')}") + " recorded",
                              self.data_table(["Date", "Procedure", "Type", "Facility",
                                               "Findings"], rows, [14, 22, 13, 18, 33])))
            else:
                items.append(("Procedures & imaging", "empty", "No procedures recorded",
                              None))
            notes.append(f"{_b('“Not recorded”')} means the onset date is undocumented "
                         "in the source — not an estimated date.")
        if "labs" in s:
            rows, flagged = [], 0
            for r in s["labs"]["rows"]:
                if r["verification_status"] == "rejected":
                    continue          # rejected values are not printed as results
                flag = r["abnormal_flag"] or ""
                if flag:
                    flagged += 1
                if r["verification_status"] == "unverified":
                    flag = (flag + "†") if flag else "†"
                rows.append([fmt_date(r["local_date"]), escape(r["analyte"]),
                             _val(_value(r["value_num"], r["value_text"])),
                             escape(r["unit"] or ""), escape(_range_text(r)),
                             escape(flag), escape(r["lab_name"] or "")])
            if rows:
                n = len(rows)
                extra = (f", {flagged} flagged by the laboratory" if flagged else "")
                items.append(("Laboratory results", "set",
                              _val(f"{n} {_plural(n, 'result')}") + " in this period" + extra,
                              self.data_table(["Date", "Analyte", "Value", "Unit",
                                               "Reported range", "Flag", "Laboratory"],
                                              rows, [14, 18, 10, 13, 16, 7, 20],
                                              right=(2,))))
            else:
                items.append(("Laboratory results", "empty",
                              "No laboratory results in this period", None))
            notes.append("Reference ranges are printed exactly as the laboratory gave "
                         "them and never converted between units, so results from "
                         "different laboratories are not directly comparable.")
        if self.history or "labs" in s:
            notes.append(f"{_b('†')} marks a value extracted from a document that you "
                         "have not yet confirmed.")
        out = self.parts(items)
        if notes:
            out.append(self.note(" ".join(notes)))
        return out

    def symptoms_title(self):
        rows = self.secs["symptoms"]["rows"]
        total = sum(r["episodes"] for r in rows)
        if not rows:
            return "Symptoms — none recorded in this period"
        if len(rows) == 1:
            r = rows[0]
            rated = (f", self-rated {r['avg_sev']:g} of 10" if r["avg_sev"] is not None
                     and float(r["avg_sev"]).is_integer() else
                     f", self-rated {r['avg_sev']:.1f} of 10" if r["avg_sev"] is not None
                     else "")
            return f"Symptoms — {_words(total)} {_plural(total, 'episode')}{rated}"
        return (f"Symptoms — {_words(total)} episodes across {_words(len(rows))} "
                "symptoms")

    def symptoms(self):
        rows = self.secs["symptoms"]["rows"]
        out = []
        if not rows:
            out.append(self.state_table([("Symptoms", "empty",
                                          "No symptoms in this period")]))
        boards = rows if len(rows) <= 4 else rows[:3]
        for r in boards:
            out.append(SymptomBoard(r["symptom_name"], r["last_seen"], r["episodes"],
                                    r["avg_sev"], r["max_sev"]))
            out.append(Spacer(1, 2 * mm))
        rest = rows[len(boards):]
        if rest:
            out.append(self.data_table(
                ["Other symptoms", "Episodes", "Mean / 10", "Peak / 10", "Last recorded"],
                [[escape(r["symptom_name"]), _val(r["episodes"]),
                  _val(f"{r['avg_sev']:.1f}") if r["avg_sev"] is not None else "not rated",
                  _val(r["max_sev"]) if r["max_sev"] is not None else "",
                  fmt_date(r["last_seen"])] for r in rest],
                [34, 13, 13, 13, 20], right=(1, 2, 3, 4)))
        note = ("Severity is self-rated on a 0–10 scale and is not a clinical "
                "instrument.")
        if sum(r["episodes"] for r in rows) == 1:
            note += (" A single episode cannot show a trend — one rating is a data "
                     "point, not a pattern.")
        out.append(self.note(note))
        return out

    def repro_title(self):
        n = len(self.secs["womens_health"]["periods"])
        return ("Reproductive health — no period started" if not n else
                f"Reproductive health — {_words(n)} {_plural(n, 'period')} started")

    def repro(self):
        sec = self.secs["womens_health"]
        items = []
        rows = [[fmt_date(p["start"]), fmt_date(p["end"]),
                 _val(p["length"], "days"),
                 _val(p["since_previous"], "days") if p["since_previous"] else ""]
                for p in sec["periods"]]
        if rows:
            n = len(rows)
            items.append(("Period", "set", _val(f"{n} {_plural(n, 'period')}") +
                          " started in this period",
                          self.data_table(["Period started", "Last day with flow",
                                           "Length", "Since previous start"], rows,
                                          [25, 25, 20, 30], right=(2, 3))))
        else:
            items.append(("Period", "empty", "No period started in this period", None))
        days = sec["days_logged"]
        if days:
            first, last = sec.get("first_logged"), sec.get("last_logged")
            when = (fmt_date(first) if first == last or not last
                    else f"{fmt_date(first)} to {fmt_date(last)}")
            items.append(("Cycle entries", "set",
                          f'{_val(f"{days} {_plural(days, "day")}")} — {when}', None))
        else:
            items.append(("Cycle entries", "empty", "No cycle entries in this period",
                          None))
        out = self.parts(items)
        if sec["symptoms"]:
            out.append(Spacer(1, 1.5 * mm))
            out.append(Chips([(name[:1].upper() + name[1:],
                               f"{n} {_plural(n, 'day')}") for name, n in sec["symptoms"]]))
        out.append(self.note(
            "A period is a run of days logged with flow. Days that were not logged are "
            f"{_b('unknown')}, not flow-free — so an unlogged stretch is a gap in the "
            "record, not a gap in the cycle."))
        return out

    def _nutrition_days(self):
        by_day: dict[str, dict] = {}
        for r in self.secs["nutrition"]["rows"]:
            by_day.setdefault(r["local_date"], {})[r["nutrient_code"]] = r
        return by_day

    def nutrition_title(self):
        n = len(self._nutrition_days())
        if not n:
            return "Nutrition — no meals with nutrient values recorded"
        return f"Nutrition — {_words(n)} {_plural(n, 'day')} of meals, five nutrients"

    def nutrition(self):
        by_day = self._nutrition_days()
        order = ["energy_kcal", "protein_g", "sodium_mg", "potassium_mg", "phosphorus_mg"]
        out = []
        rows = []
        for d in sorted(by_day):
            row = [fmt_date(d)]
            for code in order:
                r = by_day[d].get(code)
                row.append(_val(f"{r['total_amount']:,.0f}", r["unit"]) if r else "")
            rows.append(row)
        if rows:
            out.append(self.data_table(["Date", "Energy", "Protein", "Sodium", "Potassium",
                                        "Phosphorus"], rows, [22, 15, 15, 15, 16, 17],
                                       right=(1, 2, 3, 4, 5)))
        else:
            out.append(self.state_table([("Meals", "empty",
                                          "No nutrition records in this period")]))
        comp = self.r["completeness"]
        start, end = _d(self.r["start"]), _d(self.r["end"])
        days = (end - start).days + 1
        logged = set(comp.get("logged_dates") or [])
        if 0 < days <= 732:
            on = [(start.fromordinal(start.toordinal() + i)).isoformat() in logged
                  for i in range(days)]
            n = comp["logged_days"]
            out.append(Spacer(1, 2.5 * mm))
            out.append(Label("Coverage · one dot per day in the period", size=6.5,
                             bold=False, track=0.14))
            out.append(Spacer(1, 1.2 * mm))
            out.append(CoverageDots(on))
            out.append(Spacer(1, 1 * mm))
            when = ""
            if logged:
                ds = sorted(logged)
                a, b = _d(ds[0]), _d(ds[-1])
                if a == b:
                    when = f" ({a.day} {a.strftime('%b')})"
                elif (b - a).days + 1 == len(ds) and a.month == b.month:
                    when = f" ({a.day}–{b.day} {b.strftime('%b')})"
                else:
                    when = f" ({a.day} {a.strftime('%b')} – {b.day} {b.strftime('%b')})"
            out.append(Legend([("set", f"{n} {_plural(n, 'day')} logged{when}"),
                               ("empty", f"{days - n} {_plural(days - n, 'day')} "
                                         "without a record")]))
        out.append(self.note(
            "Totals sum only the items logged on that day; a blank cell means nothing "
            "was recorded, never zero intake. Low values on partially logged days "
            "measure logging, not eating."))
        return out

    def activity_title(self, short):
        s = self.secs
        act = len(s["activity"]["rows"]) if "activity" in s else 0
        slp = sum(r["nights"] for r in s["sleep"]["rows"]) if "sleep" in s else 0
        if not act and not slp:
            what = {"Activity & sleep": "movement and rest, unrecorded",
                    "Activity": "movement, unrecorded", "Sleep": "rest, unrecorded"}[short]
            return f"{short} — {what}"
        bits = []
        if "activity" in s:
            bits.append(f"{_words(act)} active {_plural(act, 'day')}")
        if "sleep" in s:
            bits.append(f"{_words(slp)} {_plural(slp, 'night')} recorded")
        return f"{short} — " + ", ".join(bits)

    def activity_sleep(self):
        s, items, out = self.secs, [], []
        if "activity" in s:
            rows = [[fmt_date(r["local_date"]), _val(r["sessions"]),
                     _val(r["minutes_recorded"], "min") if r["minutes_recorded"] is not None
                     else "not recorded",
                     _val(r["sessions_with_duration"]),
                     _val(f"{r['steps_recorded']:,}") if r["steps_recorded"] else ""]
                    for r in s["activity"]["rows"]]
            if rows:
                n = len(rows)
                items.append(("Activity", "set",
                              _val(f"{n} {_plural(n, 'day')}") + " with activity recorded",
                              self.data_table(["Date", "Sessions", "Minutes recorded",
                                               "With duration", "Steps"], rows,
                                              [22, 14, 22, 20, 18], right=(1, 2, 3, 4))))
            else:
                items.append(("Activity", "empty", "No activity recorded in this period",
                              None))
        if "sleep" in s:
            rows = [[fmt_date(r["wake_date"]), _val(r["nights"]),
                     _val(f"{r['minutes_asleep_recorded'] / 60:.1f}", "h")
                     if r["minutes_asleep_recorded"] else "not recorded",
                     _val(r["nights_with_duration"]),
                     _val(f"{r['avg_quality']:.1f}", "/ 5") if r["avg_quality"] else ""]
                    for r in s["sleep"]["rows"]]
            if rows:
                n = sum(r["nights"] for r in s["sleep"]["rows"])
                items.append(("Sleep", "set", _val(f"{n} {_plural(n, 'night')}") +
                              " recorded",
                              self.data_table(["Night ending", "Nights", "Time asleep",
                                               "With duration", "Quality"], rows,
                                              [22, 14, 22, 20, 18], right=(1, 2, 3, 4))))
            else:
                items.append(("Sleep", "empty", "No sleep records in this period", None))
            nwd = self.r["completeness"]["nights_without_duration"]
            items.append(("Nights without duration", None,
                          f"{nwd} — no night is missing a recorded duration" if not nwd
                          else f"{_val(nwd)} — counted as nights, left out of totals",
                          None))
        out += self.parts(items)
        if "sleep" in s:
            out.append(self.note(
                f"A night is filed under the {_b('morning it ended')}, not the evening "
                "it began. Time asleep and time in bed stay separate measurements and "
                "are never merged into one figure."))
        return out

    def associations_title(self):
        n = len(self.secs["associations"]["rows"])
        if not n:
            return "Association analysis — too few recorded days to test any pair"
        return (f"Association analysis — {_words(n)} food → symptom "
                f"{_plural(n, 'pair')} tested (exploratory)")

    def associations(self):
        sec = self.secs["associations"]
        rows, out = sec["rows"], []
        if not rows:
            out.append(self.state_table([(
                "Pairs tested", "empty",
                "No pair had enough recorded days: a food needs at least 5 logged "
                "days and a symptom at least 3 episodes in this period")]))
        else:
            n_days, total = sec["logged_days"], sec["total_days"]
            out.append(self.state_table([(
                "Basis", "set",
                f'{_val(f"{n_days} of {total}")} days logged · '
                f'{_val(sec["n_foods"])} {_plural(sec["n_foods"], "food")} × '
                f'{_val(sec["n_symptoms"])} {_plural(sec["n_symptoms"], "symptom")} · '
                f'symptom within {sec["lag_hours"]:g} h of eating')]))
            out.append(Spacer(1, 1.5 * mm))
            table = []
            for r in rows:
                q = "—" if r["q_value"] is None else f"{r['q_value']:.3f}"
                table.append([
                    escape(f"{r['food']} → {r['symptom']}"),
                    _val(f"{r['exposed_with']}/{r['exposed_days']}"),
                    _val(f"{r['unexposed_with']}/{r['unexposed_days']}"),
                    _val(f"{r['risk_diff']:+.2f}"),
                    escape(f"{r['ci_low']:+.2f} to {r['ci_high']:+.2f}"),
                    escape(q),
                    escape(ASSOCIATION_LEVEL.get(r["level"], r["level"]))])
            out.append(self.data_table(
                ["Food → symptom", "With food", "Without", "Difference", "95% interval",
                 "q (FDR)", "Reading"], table, [30, 11, 11, 11, 16, 9, 12],
                right=(1, 2, 3, 5)))
        out.append(self.note(
            "Exploratory, not clinical. “With food” counts logged days the food was eaten "
            "that had the symptom within the window; “Without” counts other logged days "
            "with the symptom. Days with no records are left out of both, never counted "
            "as symptom-free. q is corrected for testing many pairs at once. This shows "
            "what went together in the records, not what caused what."))
        return out

    def completeness(self):
        c = self.r["completeness"]
        rows = [
            ["Meal records", f"{_val(c['logged_days'])} of {c['days']} days",
             f"{c['coverage_pct']}% coverage"],
            ["Extracted values awaiting confirmation", _val(c["unverified"]),
             "Marked †" if c["unverified"] else "Nothing marked †"],
            ["Scheduled doses without a recorded outcome", _val(c["doses_pending"]),
             "Not counted as taken" if c["doses_pending"] else "None counted as taken"],
            ["Nights without a recorded sleep duration",
             _val(c["nights_without_duration"]),
             "Left out of totals" if c["nights_without_duration"] else "No partial nights"],
        ]
        out = [self.data_table(["Measure", "Count", "Reading"], rows, [52, 22, 26],
                               right=(1, 2))]
        if self.r.get("excluded"):
            labels = {k: lbl for k, lbl, _d in SELECTABLE}
            out.append(self.note(
                "Sections not included: "
                + escape(", ".join(labels.get(k, k) for k in self.r["excluded"]))
                + ". These were deselected for this report; nothing was omitted "
                "silently."))
        out.append(Spacer(1, 2 * mm))
        prov = Paragraph(
            f"{_b('Provenance')} — every value carries its origin and retrieval date: "
            "user entered · imported file · OCR extraction (unverified until confirmed, "
            "marked †) · device · reference database (e.g. USDA FoodData Central) · "
            "calculated by this application.", self.st["prov"])
        t = Table([[prov]], colWidths=[self.W])
        t.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.2 * mm, RULE),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 2.2 * mm)]))
        out.append(t)
        return out

    def closing(self):
        F = fonts()
        gen = _d(self.r["generated"])
        txt = (f'<font name="{F["serif"]}" size="9.5" color="{_hex(DEEP)}">Summary, not '
               f'a clinical opinion.</font> Generated locally on {gen.day} '
               f'{gen.strftime("%B")} {gen.year} for '
               f'{_span_short(self.r["start"], self.r["end"])} from records you entered '
               "or imported. This document has not been reviewed by a clinician, and no "
               "data left this machine. Sections with no entries mean "
               f"{_b('nothing was recorded')} — never zero, and never evidence that "
               "nothing happened.")
        t = Table([[Paragraph(txt, self.st["closing"])]], colWidths=[self.W])
        t.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.5 * mm, DEEP),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 2.4 * mm)]))
        t.keepWithNext = False
        return [Spacer(1, 4 * mm), t]

    # -- masthead + index -----------------------------------------------------
    def stats(self):
        r, s = self.r, self.secs
        days = r["completeness"]["days"]
        out = [(f"{days:,}", _plural(days, "day"), "Reporting period")]
        if "symptoms" in s and s["symptoms"]["rows"]:
            rows = s["symptoms"]["rows"]
            total = sum(x["episodes"] for x in rows)
            top = rows[0]
            if len(rows) == 1:
                lbl = f"Symptom · {top['symptom_name']}"
                if top["avg_sev"] is not None:
                    lbl += f", {top['avg_sev']:g}/10" if float(top["avg_sev"]).is_integer() \
                        else f", {top['avg_sev']:.1f}/10"
            else:
                lbl = f"Symptoms · {len(rows)} kinds, most often {top['symptom_name']}"
            out.append((f"{total:,}", _plural(total, "episode"), lbl))
        if "womens_health" in s:
            sec = s["womens_health"]
            n, p = sec["days_logged"], len(sec["periods"])
            out.append((f"{n}", _plural(n, "day"),
                        f"{_plural(n, 'Cycle entry', 'Cycle entries')} · "
                        + ("no period" if not p else f"{p} {_plural(p, 'period')}")))
        comp = r["completeness"]
        meal = (f"{comp['coverage_pct']}", "%",
                f"Meal coverage · {comp['logged_days']} of {days} days")
        extra = []
        if "medications" in s:
            n = len(s["medications"]["rows"])
            extra.append((f"{n}", _plural(n, "regimen"), "Medications · active"))
        if "labs" in s:
            n = len([x for x in s["labs"]["rows"] if x["verification_status"] != "rejected"])
            extra.append((f"{n}", _plural(n, "result"), "Laboratory · in period"))
        out = out[:3] + [meal]
        for e in extra:
            if len(out) >= 4:
                break
            out.insert(len(out) - 1, e)
        return out[:4]

    def index(self, plan):
        cells = [IndexCell(f"{i + 1:02d}", short, anchor, self.pages.get(anchor))
                 for i, (anchor, short, _full, _fn) in enumerate(plan)]
        while len(cells) % 3:
            cells.append(IndexCell("", "", "", None))
        rows = [cells[i:i + 3] for i in range(0, len(cells), 3)]
        t = Table(rows, colWidths=[self.W / 3] * 3, hAlign="LEFT")
        style = [("LINEABOVE", (0, 0), (-1, 0), 0.6 * mm, DEEP),
                 ("LINEBELOW", (0, -1), (-1, -1), 0.2 * mm, RULE),
                 ("LINEBELOW", (0, 0), (-1, -2), 0.2 * mm, RULE_SOFT),
                 ("LINEBEFORE", (1, 0), (-1, -1), 0.2 * mm, RULE_SOFT),
                 ("LEFTPADDING", (0, 0), (0, -1), 0),
                 ("LEFTPADDING", (1, 0), (-1, -1), 4 * mm),
                 ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm),
                 ("TOPPADDING", (0, 0), (-1, -1), 2.3 * mm),
                 ("BOTTOMPADDING", (0, 0), (-1, -1), 2.3 * mm)]
        t.setStyle(TableStyle(style))
        return t

    def story(self):
        r = self.r
        title = "Health Summary" if r["title"] == "Health summary" else r["title"]
        gen = _d(r["generated"])
        period = (f"{_span_long(r['start'], r['end'])} · generated "
                  f"{gen.day} {gen.strftime('%b')} {gen.year} on this device")
        plan = self.plan()
        story = [Masthead(title, period, self.stats()), Spacer(1, 5 * mm),
                 self.index(plan), Spacer(1, 6.5 * mm)]
        for i, (anchor, _short, full, fn) in enumerate(plan):
            # a heading never sits alone at the foot of a page
            story.append(CondPageBreak(45 * mm))
            story.append(SectionHead(f"{i + 1:02d}", full, anchor))
            story += fn()
            story.append(Spacer(1, 6.5 * mm))
        story += self.closing()
        return story, plan


class _Doc(BaseDocTemplate):
    """Records which page each section starts on (first pass) and draws the
    paper, running header and footer (both passes)."""

    def __init__(self, target, *, pagesize, info, report, **kw):
        super().__init__(target, pagesize=pagesize, **kw)
        self.info = info                       # from the first pass, or {}
        self.report = report
        self.seen: dict[str, int] = {}         # anchor -> page
        self.titles: dict[str, str] = {}
        self.at_top: dict[str, bool] = {}
        W, H = pagesize
        lr = 17 * mm
        first = Frame(lr, 16 * mm, W - 2 * lr, H - 15 * mm - 16 * mm, id="first",
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        later = Frame(lr, 16 * mm, W - 2 * lr, H - 21 * mm - 16 * mm, id="later",
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([
            PageTemplate("first", [first], onPage=self._decorate, autoNextPageTemplate="later"),
            PageTemplate("later", [later], onPage=self._decorate),
        ])

    def afterFlowable(self, flowable):
        if isinstance(flowable, SectionHead):
            self.seen.setdefault(flowable.anchor, self.page)
            self.titles[flowable.anchor] = flowable.title
            f = self.frame
            used = (f._y1 + f._height - f._topPadding) - f._y
            self.at_top[flowable.anchor] = used <= flowable.height + 1 * mm

    def _decorate(self, canv, doc):
        F = fonts()
        W, H = self.pagesize
        lr = 17 * mm
        canv.saveState()
        canv.setFillColor(PAPER)
        canv.rect(0, 0, W, H, stroke=0, fill=1)
        page = canv.getPageNumber()
        total = self.info.get("total") or page
        if page > 1:
            head = self.info.get("heads", {}).get(page, "")
            y = H - 10 * mm - 6.8
            right = f"Health summary · {_span_short(self.report['start'], self.report['end'])}"
            rw = pdfmetrics.stringWidth(right, F["sans"], 6.8) + 0.05 * 6.8 * len(right)
            _draw_tracked(canv, W - lr, y, right, F["sans"], 6.8, 0.05, FOOT_GREY, "right")
            room = W - 2 * lr - rw - 6 * mm
            text = head.upper()
            while text and _tracked_width(text, F["bold"], 6.8, 0.14) > room:
                text = text[:-2] + "…" if len(text) > 2 else ""
            _draw_tracked(canv, lr, y, text, F["bold"], 6.8, 0.14, HEAD_GREY)
            canv.setStrokeColor(RULE_SOFT)
            canv.setLineWidth(0.2 * mm)
            canv.line(lr, y - 1.6 * mm, W - lr, y - 1.6 * mm)
        fy = 8 * mm
        canv.setStrokeColor(RULE_SOFT)
        canv.setLineWidth(0.2 * mm)
        canv.line(lr, fy + 6.4 + 1.8 * mm, W - lr, fy + 6.4 + 1.8 * mm)
        _draw_tracked(canv, lr, fy + 1, "Generated locally · no data left this machine",
                      F["sans"], 6.4, 0.05, FOOT_GREY)
        canv.setFillColor(FOOT_NUM)
        canv.setFont(F["bold"], 7.2)
        canv.drawRightString(W - lr, fy + 1, f"{page} / {total}")
        canv.restoreState()


def _build(report, target, profile, pagesize, info):
    W = pagesize[0] - 2 * 17 * mm
    b = _Builder(report, profile, W, pages=info.get("pages"))
    story, _plan = b.story()
    gen = _d(report["start"]), _d(report["end"])
    title = f"Health Summary — {_span_long(*gen).replace(' — ', ' to ')}"
    doc = _Doc(target, pagesize=pagesize, info=info, report=report, title=title,
               author="Personal Health (local)", subject=report["title"],
               creator="Personal Health (local)", leftMargin=17 * mm,
               rightMargin=17 * mm, topMargin=15 * mm, bottomMargin=16 * mm)
    doc.build(story)
    return doc


def render_bytes(report: dict, *, profile=None, page_size: str = "letter") -> bytes:
    """The finished PDF as bytes (two passes: the second knows page numbers)."""
    pagesize = PAGE_SIZES.get(str(page_size).lower(), LETTER)
    first = _build(report, io.BytesIO(), profile, pagesize, {})
    # a page's header names the section the page opens with: one that starts at
    # the top of it, otherwise the section carried over from the page before
    heads, order = {}, sorted(first.seen.items(), key=lambda kv: kv[1])
    for p in range(2, first.page + 1):
        top = [first.titles[a] for a, pg in order if pg == p and first.at_top.get(a)]
        before = [first.titles[a] for a, pg in order if pg < p]
        heads[p] = top[0] if top else (before[-1] if before else "")
    info = {"pages": dict(first.seen), "total": first.page, "heads": heads}
    buf = io.BytesIO()
    _build(report, buf, profile, pagesize, info)
    return buf.getvalue()


def render(report: dict, path, *, profile=None, page_size: str = "letter") -> Path:
    data = render_bytes(report, profile=profile, page_size=page_size)
    Path(path).write_bytes(data)
    return Path(path)


def profile_of(con) -> dict | None:
    row = con.execute("select display_name, birth_year, sex_at_birth from profile "
                      "where profile_id=1").fetchone()
    return dict(row) if row else None


def health_summary_pdf(con, path, start: str, end: str, *, title="Health summary",
                       include=None, page_size: str = "letter"):
    """Back-compatible entry point: build then render."""
    from .report import build
    report = build(con, start, end, title=title, include=include)
    return render(report, path, profile=profile_of(con), page_size=page_size)
