"""Plain reportlab helpers (fonts, styles, a table, a footer) used by the
Patterns export. The health summary has its own design in pdf.py."""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, Table, TableStyle

_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    # Windows: without one of these the PDF falls back to Helvetica, which has
    # no arrow or dash glyphs
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


def _font() -> str:
    for path in _FONT_CANDIDATES:
        if Path(path).exists():
            try:
                pdfmetrics.registerFont(TTFont("Body", path))
                return "Body"
            except Exception:
                continue
    return "Helvetica"


def _styles(font: str) -> dict:
    base = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=base["BodyText"], fontName=font, fontSize=9,
                          leading=12, alignment=TA_LEFT)
    return {
        "body": body,
        "small": ParagraphStyle("small", parent=body, fontSize=7.5, leading=9.5,
                                textColor=colors.HexColor("#4a545e")),
        "cell": ParagraphStyle("cell", parent=body, fontSize=8, leading=9.5),
        "h": ParagraphStyle("h", parent=base["Heading2"], fontName=font, fontSize=11,
                            spaceBefore=10, spaceAfter=4),
        "sub": ParagraphStyle("sub", parent=base["Heading3"], fontName=font, fontSize=9.5,
                              spaceBefore=6, spaceAfter=2),
        "title": ParagraphStyle("t", parent=base["Title"], fontName=font, fontSize=16,
                                spaceAfter=2),
    }


def _table(header, rows, widths, font, st):
    # cells are user text: escape it, or reportlab reads "<...>" as markup and
    # silently drops or restyles words in a clinical document
    data = [[Paragraph(escape(str(c)), st["cell"]) for c in header]]
    data += [[Paragraph("" if c is None else escape(str(c)), st["cell"]) for c in row]
             for row in rows]
    t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#4a545e")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.4, colors.HexColor("#8f9aa4")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#dfe4e9")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.HexColor("#6f7b87"))
    canvas.drawString(0.7 * inch, 0.42 * inch,
                      "Generated locally · no data left this machine")
    canvas.drawRightString(LETTER[0] - 0.7 * inch, 0.42 * inch, f"page {doc.page}")
    canvas.restoreState()
