"""The redesigned Health Summary: layout facts, offline-ness, preview and print."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, datetime

import pytest

from health.db.connection import open_db
from health.reporting import pdf as PDF
from health.reporting import report as REP
from health.services import records as R

START, END = "2026-08-16", "2026-11-16"


def _text(data: bytes) -> str:
    import io
    from pypdf import PdfReader
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)


@pytest.fixture()
def con(tmp_path):
    c = open_db(tmp_path / "design.db")
    R.log_symptom(c, "bloating", datetime(2026, 11, 15, 14, 0), "UTC", severity=4)
    yield c
    c.close()


def test_masthead_index_and_numbered_sections(con):
    data = PDF.render_bytes(REP.build(con, START, END), page_size="a4")
    text = _text(data)
    assert "Health Summary" in text
    assert "16 AUGUST — 16 NOVEMBER 2026" in text
    assert "REPORTING PERIOD" in text and "93" in text
    assert "Symptoms — one episode, self-rated 4 of 10" in text
    assert "LAST RECORDED 15 NOV 2026" in text
    assert "A single episode cannot show a trend" in text
    assert "Data completeness — how far this record can be trusted" in text
    assert "Summary, not a clinical opinion." in text


def test_index_shows_real_page_numbers_and_footer_counts_pages(con):
    from pypdf import PdfReader
    import io
    data = PDF.render_bytes(REP.build(con, START, END), page_size="letter")
    pages = PdfReader(io.BytesIO(data)).pages
    n = len(pages)
    assert f"1 / {n}" in pages[0].extract_text()
    assert f"{n} / {n}" in pages[-1].extract_text()


def test_paper_size_is_honoured(con):
    from pypdf import PdfReader
    import io
    for size, (w, h) in (("a4", (595, 842)), ("letter", (612, 792))):
        page = PdfReader(io.BytesIO(PDF.render_bytes(REP.build(con, START, END),
                                                      page_size=size))).pages[0]
        assert (round(float(page.mediabox.width)), round(float(page.mediabox.height))) == (w, h)


def test_no_remote_references_or_scripts(con):
    data = PDF.render_bytes(REP.build(con, START, END))
    for bad in (b"http://", b"https://", b"/JavaScript", b"/JS ", b"/URI"):
        assert bad not in data


def test_long_tables_flow_across_pages(tmp_path):
    from health.services import clinical as CL
    c = open_db(tmp_path / "long.db")
    for i in range(120):
        d = date.fromordinal(date(2026, 8, 16).toordinal() + i % 90)
        CL.log_activity(c, "walk", datetime(d.year, d.month, d.day, 7, i % 50), "UTC",
                        minutes=20 + i % 30)
    data = PDF.render_bytes(REP.build(c, START, END))
    assert "ACTIVITY" in _text(data)
    c.close()


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_screen_previews_the_same_pdf_it_saves_and_prints(app, tmp_path):
    from health.ui.app import make_window, open_reports, seed_demo
    db = tmp_path / "screen.db"
    c = open_db(db)
    seed_demo(c)
    c.close()
    w = make_window("light", db, day=date(2026, 11, 13), backup_directory=None,
                    backup_on_close=False, backup_timer=False)
    try:
        s = open_reports(w)
        app.processEvents()
        assert s.page_count() >= 1                       # shown on screen
        assert "Page 1 of" in s.page_label.text()
        out = s.export(tmp_path / "saved.pdf")
        assert out.read_bytes()[:4] == b"%PDF"
        # changing the selection rebuilds the preview
        before = s.pdf_bytes
        s.boxes["symptoms"].setChecked(False)
        s.refresh_preview()
        assert s.pdf_bytes != before
        assert "Symptoms" in _text(s.pdf_bytes).split("Sections not included")[1]
        # printing goes through the real print path, here into a PDF file
        from PySide6.QtPrintSupport import QPrinter
        pr = QPrinter(QPrinter.PrinterMode.HighResolution)
        pr.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        pr.setOutputFileName(str(tmp_path / "printed.pdf"))
        pr.setFullPage(True)
        assert s.print_report(pr) is True
        assert (tmp_path / "printed.pdf").stat().st_size > 10_000
        # paper size choice reaches the file
        s.paper.setCurrentIndex(s.paper.findData("a4"))
        s.refresh_preview()
        assert "A4" in s.page_label.text()
    finally:
        w.close()
