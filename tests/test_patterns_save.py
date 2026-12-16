"""Patterns can be saved: a PDF to print, or a picture of both charts."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import timedelta

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog

from health.db.connection import open_db
from health.ui import app as A


@pytest.fixture
def patterns(tmp_path):
    QApplication.instance() or QApplication([])
    db = tmp_path / "hist.db"
    con = open_db(db)
    A.seed_demo(con)
    A.seed_demo_history(con)
    con.close()
    w = A.make_window("light", db, day=A.DEMO_DAY + timedelta(days=1),
                      backup_directory=tmp_path / "bk",
                      backup_on_close=False, backup_timer=False)
    w.rail.destination.emit("patterns")
    yield w
    w.close()


def test_save_button_writes_a_printable_pdf(patterns, tmp_path, monkeypatch):
    out = tmp_path / "patterns"                     # no extension typed
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: (str(out), "")))
    view = patterns.pattern_view
    assert view.save_btn.isEnabled()
    view.save_btn.click()
    pdf = out.with_suffix(".pdf")
    assert pdf.exists() and pdf.read_bytes()[:5] == b"%PDF-"
    from pypdf import PdfReader
    text = "".join(p.extract_text() for p in PdfReader(str(pdf)).pages)
    assert "Food and symptom patterns" in text
    assert "Every pair, strongest evidence first" in text
    best = patterns.pattern_export["results"][0]
    assert best.food.split()[0] in text
    assert "Saved patterns.pdf" in patterns.status.message.text()


def test_save_as_png_stacks_both_charts(patterns, tmp_path):
    from PIL import Image
    out = A.save_patterns(patterns, tmp_path / "charts.png")
    assert out.suffix == ".png"
    img = Image.open(out)
    cover = Image.open(patterns.pattern_export["cover_path"])
    assert img.width == cover.width and img.height > cover.height


def test_cancel_saves_nothing(patterns, tmp_path, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: ("", "")))
    assert A.save_patterns(patterns) is None
