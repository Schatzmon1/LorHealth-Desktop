"""Save the Patterns screen: a printable PDF, or one picture of both charts.

The PDF carries the same things the screen shows, in the same order: how much
was logged, the chart of every pair, the strongest pair day by day, the table
of every pair (including the ones that found nothing), and the caveat.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer

from .pdf_basic import _font, _footer, _styles, _table

LEVEL_TEXT = {"repeated_association": "repeats", "possible_association": "possible",
              "no_clear_pattern": "no pattern", "insufficient_data": "too few days"}
CAVEAT = ("Every pair tested is shown, including the ones that found nothing. A bar "
          "to the right of the dashed line means the symptom came more often on days "
          "with that food. This shows what went together in your records, not what "
          "caused what. Not a medical assessment.")


def _image(path, width: float) -> Image:
    w, h = ImageReader(str(path)).getSize()
    return Image(str(path), width=width, height=width * h / w)


def summary_line(meta: dict, n_foods: int, n_symptoms: int) -> str:
    return (f"{meta['logged_days']} of {meta['total_days']} days logged "
            f"({meta['coverage_pct']:.0f}% coverage) · {meta['pairs']} pairs tested · "
            f"{n_foods} foods × {n_symptoms} symptoms")


def save_pdf(path, *, results, cover_path, ribbon_path, meta: dict, start: str,
             end: str, n_foods: int, n_symptoms: int) -> Path:
    path = Path(path)
    font = _font()
    st = _styles(font)
    width = LETTER[0] - 1.4 * inch
    story = [
        Paragraph("Food and symptom patterns", st["title"]),
        Paragraph(escape(f"{start} to {end} · made {date.today().isoformat()}"), st["small"]),
        Spacer(1, 6),
        Paragraph(escape(summary_line(meta, n_foods, n_symptoms)), st["body"]),
        Paragraph("Did a symptom follow a food more often? Every pair checked", st["h"]),
        _image(cover_path, width),
        Paragraph("The strongest pair, day by day", st["h"]),
        _image(ribbon_path, width),
        Paragraph("Every pair, strongest evidence first", st["h"]),
    ]
    rows = [[f"{r.food} → {r.symptom}",
             f"{r.exposed_with}/{r.exposed_days} vs {r.unexposed_with}/{r.unexposed_days}",
             f"{r.risk_diff:+.2f}", f"{r.ci_low:+.2f} to {r.ci_high:+.2f}",
             "-" if r.q_value is None else f"{r.q_value:.3f}",
             LEVEL_TEXT.get(r.level, r.level)] for r in results]
    story.append(_table(["Pair", "Symptom days (with food vs without)", "Risk diff",
                         "95% CI", "FDR q", "Result"], rows,
                        [2.1 * inch, 1.5 * inch, 0.6 * inch, 1.0 * inch, 0.5 * inch,
                         0.8 * inch], font, st))
    story += [Spacer(1, 8), Paragraph(escape(CAVEAT), st["small"])]
    doc = SimpleDocTemplate(str(path), pagesize=LETTER, leftMargin=0.7 * inch,
                            rightMargin=0.7 * inch, topMargin=0.6 * inch,
                            bottomMargin=0.7 * inch, title="Food and symptom patterns")
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return path


def save_png(path, *, cover_path, ribbon_path, gap: int = 40) -> Path:
    """Both charts stacked into one picture, on white."""
    from PIL import Image as PILImage
    path = Path(path)
    a = PILImage.open(cover_path).convert("RGB")
    b = PILImage.open(ribbon_path).convert("RGB")
    if b.width != a.width:
        b = b.resize((a.width, round(b.height * a.width / b.width)))
    out = PILImage.new("RGB", (a.width, a.height + gap + b.height), "white")
    out.paste(a, (0, 0))
    out.paste(b, (0, a.height + gap))
    out.save(path)
    return path
