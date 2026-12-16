"""Design tokens. One module, both themes, no colour literals in widgets."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    name: str
    bg: str
    panel: str
    panel_alt: str
    rail: str
    ink: str
    ink2: str
    ink3: str
    rule: str
    rule2: str
    accent: str
    accent_soft: str
    amber_ink: str
    amber_bg: str
    amber_rule: str
    chip_bg: str
    chip_ink: str
    chip_rule: str
    fill: str
    fill_strong: str
    danger_ink: str
    shadow: str
    # the rail is its own surface: dark in both themes, so it needs its own inks
    rail_ink: str = "#eef1f6"
    rail_ink2: str = "#aab4c3"
    rail_ink3: str = "#7f8a9b"
    rail_hover: str = "#2a3648"
    rail_active: str = "#34435a"
    rail_rule: str = "#2f3b4d"
    # text and hover on a filled accent button
    on_accent: str = "#ffffff"
    accent_hover: str = "#2a4bb0"
    # a calm "done" state: taken doses, saved values
    ok_ink: str = "#1f6b4a"
    ok_bg: str = "#e4f3ea"
    ok_rule: str = "#9fcfb5"
    danger_bg: str = "#fbeaec"

    # type scale, px
    t_chip = 12
    t_meta = 13
    t_base = 14
    t_section = 17
    t_screen = 22
    t_numeral = 28
    # corner radii, px: cards and panels / buttons and fields
    radius = 10
    radius_s = 6
    font_family = '"Segoe UI", "Inter", "Helvetica Neue", "DejaVu Sans", sans-serif'


LIGHT = Theme(
    name="light",
    bg="#f4f2ee", panel="#ffffff", panel_alt="#faf9f6", rail="#1e2836",
    ink="#1b2430", ink2="#465163", ink3="#667284",
    rule="#dedad2", rule2="#ebe8e1",
    accent="#3558c8", accent_soft="#e8edfb",
    amber_ink="#7a4f00", amber_bg="#fdf3d9", amber_rule="#d9b45a",
    chip_bg="#eef0f4", chip_ink="#3a4555", chip_rule="#b9c0cc",
    fill="#efede8", fill_strong="#d5d1c8",
    danger_ink="#a3303c", shadow="#00000018",
)

DARK = Theme(
    name="dark",
    bg="#141a22", panel="#1b232d", panel_alt="#202a35", rail="#10161d",
    ink="#e9edf2", ink2="#b3bdc9", ink3="#8a95a3",
    rule="#313c49", rule2="#273140",
    accent="#7f9cf5", accent_soft="#1f2a44",
    amber_ink="#ecc77e", amber_bg="#2e2615", amber_rule="#8a6b23",
    chip_bg="#242e3a", chip_ink="#d2dae3", chip_rule="#5d6978",
    fill="#252f3b", fill_strong="#3b4756",
    danger_ink="#f0a0a8", shadow="#00000055",
    rail_ink="#e9edf2", rail_ink2="#a3aebd", rail_ink3="#77828f",
    rail_hover="#1c2530", rail_active="#263243", rail_rule="#222c38",
    on_accent="#10161d", accent_hover="#98b0f8",
    ok_ink="#8fd3ae", ok_bg="#18301f", ok_rule="#2f6a48", danger_bg="#3a1d21",
)

#: the coloured bar beside each timeline row, by kind of entry
TYPE_ACCENT = {
    "meal": "#2e7d5b", "dose": "#3558c8", "symptom": "#a3303c",
    "measurement": "#6b4c9e", "document": "#667284", "note": "#667284",
    "reproductive": "#b0487c",
}

# spacing is a 4 px grid: 4 / 8 / 12 / 16 / 24 / 32
S1, S2, S3, S4, S5, S6 = 4, 8, 12, 16, 24, 32

RAIL_W, TOPBAR_H, INSPECTOR_W, STATUS_H = 228, 64, 300, 36
MIN_W, MIN_H, DEF_W, DEF_H = 1100, 700, 1280, 820


def arrow_icons(theme: Theme) -> dict[str, str]:
    """Small up/down arrows for combo and spin boxes, drawn in the theme's ink.

    Qt style sheets can only take an arrow from an image file, so the two
    arrows are painted once per theme into the temp folder.
    """
    import tempfile
    from pathlib import Path

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen

    folder = Path(tempfile.gettempdir()) / "personal-health-ui"
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, str] = {}
    for name, points in (("down", ((5, 8), (10, 13), (15, 8))),
                         ("up", ((5, 12), (10, 7), (15, 12)))):
        path = folder / f"arrow-{name}-{theme.name}.png"
        img = QImage(20, 20, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(theme.ink2))
        pen.setWidthF(1.8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(x, y) for x, y in points])
        p.end()
        img.save(str(path))
        out[name] = path.as_posix()
    # the tick inside a checked box, in the colour that sits on the accent
    path = folder / f"check-{theme.name}.png"
    img = QImage(16, 16, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(theme.on_accent))
    pen.setWidthF(2.0)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.drawPolyline([QPointF(3.5, 8.5), QPointF(6.8, 11.5), QPointF(12.5, 4.8)])
    p.end()
    img.save(str(path))
    out["check"] = path.as_posix()
    return out
