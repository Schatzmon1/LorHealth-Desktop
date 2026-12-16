"""Reports — choose what goes in, see it, then save or print it.

Nothing is included by default just because it exists: each section is a
checkbox the user can see. The preview on this screen is the PDF itself, drawn
from the same bytes that "Save as PDF…" writes and "Print…" sends to the
printer, so what you see is exactly what the file contains.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import (QByteArray, QBuffer, QDate, QIODevice, QLocale, QMargins,
                            QRect, QSize, Qt, QTimer)
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from ..reporting import pdf as PDF
from ..reporting import report as REP
from ..services import modules as MOD
from .shell import Inspector, label
from .theme import S1, S2, S3, S4, S5, Theme

try:                                   # Qt PDF ships with the PySide6 wheels
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtPdfWidgets import QPdfView
    HAVE_QTPDF = True
except Exception:                      # pragma: no cover - only on a stripped Qt
    HAVE_QTPDF = False

PAPER = [("letter", "Letter (US)"), ("a4", "A4")]


def default_paper() -> str:
    """Letter where the system uses US measurements, A4 everywhere else."""
    try:
        if QLocale.system().measurementSystem() == QLocale.MeasurementSystem.ImperialUSSystem:
            return "letter"
    except Exception:
        pass
    return "a4"


class ReportsScreen(QWidget):
    def __init__(self, theme: Theme, con, day: date):
        super().__init__()
        self.theme = theme
        self.con = con
        self.day = day
        self.exported_path = None
        self.pdf_bytes = b""
        #: called with (path, opened_from_the_button) after a PDF is written
        self.on_exported = None

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S3, S5, S3)
        col.setSpacing(S2)

        # -- dates, paper and the two actions on one row ----------------------
        top = QHBoxLayout()
        top.setSpacing(S2)
        top.addWidget(label("Dates", theme, "section"))
        self.start = QDateEdit()
        self.start.setCalendarPopup(True)
        self.start.setDisplayFormat("d MMM yyyy")
        self.start.setDate(QDate(day.year, day.month, day.day).addMonths(-3))
        top.addWidget(self.start)
        top.addWidget(label("to", theme, "tiny"))
        self.end = QDateEdit()
        self.end.setCalendarPopup(True)
        self.end.setDisplayFormat("d MMM yyyy")
        self.end.setDate(QDate(day.year, day.month, day.day))
        top.addWidget(self.end)
        # the end can never be set before the start: the picker refuses it
        self.end.setMinimumDate(self.start.date())
        self.start.dateChanged.connect(lambda d: self.end.setMinimumDate(d))
        top.addSpacing(S3)
        top.addWidget(label("Paper", theme, "tiny"))
        self.paper = QComboBox()
        for key, title in PAPER:
            self.paper.addItem(title, key)
        self.paper.setCurrentIndex([k for k, _t in PAPER].index(default_paper()))
        top.addWidget(self.paper)
        top.addStretch(1)
        self.print_btn = QPushButton("Print…")
        self.print_btn.setCursor(Qt.PointingHandCursor)
        self.print_btn.clicked.connect(lambda _checked=False: self.print_report())
        top.addWidget(self.print_btn)
        self.export_btn = QPushButton("Save as PDF…")
        self.export_btn.setObjectName("primary")
        self.export_btn.setCursor(Qt.PointingHandCursor)
        self.export_btn.clicked.connect(lambda _checked=False: self.export())
        top.addWidget(self.export_btn)
        col.addLayout(top)

        # -- what to include: a compact grid, details in the tooltip ----------
        grid = QGridLayout()
        grid.setHorizontalSpacing(S4)
        grid.setVerticalSpacing(S1)
        self.boxes: dict[str, QCheckBox] = {}
        for i, (name, title, detail) in enumerate(MOD.SELECTABLE):
            box = QCheckBox(title.replace("&", "&&"))   # a lone & would underline
            box.setChecked(MOD.reportable(con, name))
            box.setToolTip(detail[:1].upper() + detail[1:])
            box.setCursor(Qt.PointingHandCursor)
            box.setStyleSheet(f"QCheckBox {{ color:{theme.ink};"
                              f" font-size:{theme.t_meta}px; }}")
            box.toggled.connect(lambda on, n=name: self._toggled(n, on))
            grid.addWidget(box, i // 3, i % 3)
            self.boxes[name] = box
        col.addLayout(grid)

        notes = QHBoxLayout()
        notes.setSpacing(S3)
        self.sensitive_note = label(
            "Reproductive health is included only when you tick it here."
            if MOD.enabled(con, "womens_health") else
            "Reproductive health is turned off, so it cannot be included. You can "
            "turn it on from Reproductive health in the menu.",
            theme, "tiny", wrap=True)
        notes.addWidget(self.sensitive_note, 1)
        self.summary = label("", theme, "tiny", wrap=True)
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        notes.addWidget(self.summary, 1)
        col.addLayout(notes)

        # -- the preview -------------------------------------------------------
        frame = QFrame()
        frame.setObjectName("reportPreview")
        frame.setStyleSheet(f"QFrame#reportPreview {{ background:{theme.fill};"
                            f" border:1px solid {theme.rule}; border-radius:{theme.radius}px; }}")
        fcol = QVBoxLayout(frame)
        fcol.setContentsMargins(S2, S2, S2, S2)
        fcol.setSpacing(S1)
        bar = QHBoxLayout()
        bar.setSpacing(S1)
        self.page_label = label("", theme, "tiny")
        bar.addWidget(self.page_label)
        bar.addStretch(1)
        self.zoom_out_btn = QPushButton("−")
        self.fit_btn = QPushButton("Fit width")
        self.whole_btn = QPushButton("Whole page")
        self.zoom_in_btn = QPushButton("+")
        for b in (self.zoom_out_btn, self.fit_btn, self.whole_btn, self.zoom_in_btn):
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(26)
            bar.addWidget(b)
        self.zoom_out_btn.setFixedWidth(32)
        self.zoom_in_btn.setFixedWidth(32)
        self.zoom_out_btn.setToolTip("Zoom out")
        self.zoom_in_btn.setToolTip("Zoom in")
        fcol.addLayout(bar)

        self.doc = None
        self.view = None
        self._buffer = None
        if HAVE_QTPDF:
            self.doc = QPdfDocument(self)
            self.view = QPdfView(frame)
            self.view.setDocument(self.doc)
            self.view.setPageMode(QPdfView.PageMode.MultiPage)
            self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
            self.view.setPageSpacing(14)
            self.view.setDocumentMargins(QMargins(12, 12, 12, 12))
            self.view.setFrameShape(QFrame.NoFrame)
            pal = self.view.palette()          # QPdfView paints its gutter in Dark
            pal.setColor(QPalette.Dark, QColor(theme.fill))
            self.view.setPalette(pal)
            self.view.pageNavigator().currentPageChanged.connect(
                lambda _p: self._update_page_label())
            fcol.addWidget(self.view, 1)
            self.zoom_out_btn.clicked.connect(lambda: self._zoom(1 / 1.2))
            self.zoom_in_btn.clicked.connect(lambda: self._zoom(1.2))
            self.fit_btn.clicked.connect(
                lambda: self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth))
            self.whole_btn.clicked.connect(
                lambda: self.view.setZoomMode(QPdfView.ZoomMode.FitInView))
        else:
            for b in (self.zoom_out_btn, self.fit_btn, self.whole_btn, self.zoom_in_btn):
                b.hide()
            msg = label("The on-screen preview needs the Qt PDF module, which is "
                        "missing from this copy of PySide6. Save as PDF still works, "
                        "and the button below opens the report in your PDF viewer.",
                        theme, "meta", wrap=True)
            fcol.addWidget(msg)
            open_btn = QPushButton("Open in PDF viewer")
            open_btn.clicked.connect(lambda _c=False: self._open_external())
            fcol.addWidget(open_btn, 0, Qt.AlignLeft)
            fcol.addStretch(1)
        col.addWidget(frame, 1)

        # rebuild the preview shortly after the last change, not on every click
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self.refresh_preview)
        self.start.dateChanged.connect(lambda _d: self._changed())
        self.end.dateChanged.connect(lambda _d: self._changed())
        self.paper.currentIndexChanged.connect(lambda _i: self._changed())
        self._refresh_summary()
        self.refresh_preview()

    # -- selection ---------------------------------------------------------
    def selection(self) -> dict[str, bool]:
        return {name: box.isChecked() for name, box in self.boxes.items()}

    def _toggled(self, name: str, on: bool) -> None:
        if name in MOD.SENSITIVE and on and not MOD.enabled(self.con, name):
            # the module is off: refuse the report rather than enable silently
            box = self.boxes[name]
            box.blockSignals(True)
            box.setChecked(False)
            box.blockSignals(False)
            self.sensitive_note.setText(
                "Reproductive health is turned off, so it cannot be included. Turn "
                "it on from Reproductive health in the menu first.")
            return
        self._changed()

    def _changed(self) -> None:
        self._refresh_summary()
        self._timer.start()

    def period(self) -> tuple[str, str]:
        return (self.start.date().toString("yyyy-MM-dd"),
                self.end.date().toString("yyyy-MM-dd"))

    def paper_size(self) -> str:
        return self.paper.currentData() or "letter"

    def _refresh_summary(self) -> None:
        start, end = self.period()
        chosen = [title for name, title, _d in MOD.SELECTABLE
                  if self.boxes[name].isChecked()]
        self.summary.setText(
            f"{len(chosen)} of {len(MOD.SELECTABLE)} sections · {start} to {end} · "
            f"{'the preview below is exactly what will be saved or printed' if chosen else 'nothing selected'}")

    def build_report(self):
        start, end = self.period()
        return REP.build(self.con, start, end, include=self.selection())

    def render_pdf(self) -> bytes:
        return PDF.render_bytes(self.build_report(), profile=PDF.profile_of(self.con),
                                page_size=self.paper_size())

    # -- preview -------------------------------------------------------------
    def refresh_preview(self) -> None:
        self._timer.stop()
        self.pdf_bytes = self.render_pdf()
        if self.doc is None:
            return
        scroll = self.view.verticalScrollBar().value()
        self.doc.close()
        buf = QBuffer(self)
        buf.setData(QByteArray(self.pdf_bytes))
        buf.open(QIODevice.ReadOnly)
        self.doc.load(buf)
        if self._buffer is not None:
            self._buffer.deleteLater()
        self._buffer = buf
        QTimer.singleShot(0, lambda: self.view.verticalScrollBar().setValue(scroll))
        self._update_page_label()

    def page_count(self) -> int:
        return self.doc.pageCount() if self.doc is not None else 0

    def _update_page_label(self) -> None:
        if self.doc is None or not self.doc.pageCount():
            self.page_label.setText("")
            return
        cur = self.view.pageNavigator().currentPage() + 1
        n = self.doc.pageCount()
        self.page_label.setText(f"Page {cur} of {n} · {self.paper.currentText()}")

    def _zoom(self, factor: float) -> None:
        if self.view.zoomMode() != QPdfView.ZoomMode.Custom:
            # start from what the eye sees now: the fitted zoom
            width = self.view.viewport().width() - 24
            pts = self.doc.pagePointSize(0).width() if self.doc.pageCount() else 612
            current = width / (pts * self.logicalDpiX() / 72) if pts else 1.0
            self.view.setZoomMode(QPdfView.ZoomMode.Custom)
            self.view.setZoomFactor(current)
        self.view.setZoomFactor(max(0.25, min(4.0, self.view.zoomFactor() * factor)))

    # -- save / print --------------------------------------------------------
    def export(self, path=None) -> Path:
        chosen_here = path is None
        if path is None:
            suggested = f"health-summary-{self.period()[1]}.pdf"
            path, _f = QFileDialog.getSaveFileName(self, "Save report as PDF",
                                                   suggested, "PDF (*.pdf)")
            if not path:
                return None
        data = self.render_pdf()        # fresh, in case the preview is mid-refresh
        Path(path).write_bytes(data)
        self.exported_path = Path(path)
        if self.on_exported is not None:
            self.on_exported(Path(self.exported_path), chosen_here)
        return self.exported_path

    def print_report(self, printer=None) -> bool:
        """Send the report to a printer. Pages are drawn from the same PDF as the
        preview. With `printer` given (tests), no dialog is shown."""
        from PySide6.QtGui import QPageLayout, QPageSize, QPainter
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        if not HAVE_QTPDF:
            self._open_external()
            return False
        self.refresh_preview()
        n = self.doc.pageCount()
        if not n:
            return False
        if printer is None:
            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            printer.setDocName(f"Health summary {self.period()[0]} to {self.period()[1]}")
            printer.setPageSize(QPageSize(QPageSize.PageSizeId.Letter
                                          if self.paper_size() == "letter"
                                          else QPageSize.PageSizeId.A4))
            printer.setPageOrientation(QPageLayout.Orientation.Portrait)
            printer.setFullPage(True)
            dlg = QPrintDialog(printer, self)
            dlg.setWindowTitle("Print report")
            dlg.setMinMax(1, n)
            if dlg.exec() != QPrintDialog.DialogCode.Accepted:
                return False
        first = printer.fromPage() or 1
        last = printer.toPage() or n
        pages = list(range(max(1, first) - 1, min(n, last)))
        dpi = min(printer.resolution(), 300)
        painter = QPainter()
        if not painter.begin(printer):
            return False
        try:
            for i, p in enumerate(pages):
                if i:
                    printer.newPage()
                pts = self.doc.pagePointSize(p)
                img = self.doc.render(p, QSize(int(pts.width() / 72 * dpi),
                                               int(pts.height() / 72 * dpi)))
                target = painter.viewport()
                scaled = img.size().scaled(target.size(), Qt.KeepAspectRatio)
                x = target.x() + (target.width() - scaled.width()) // 2
                y = target.y() + (target.height() - scaled.height()) // 2
                painter.drawImage(QRect(x, y, scaled.width(), scaled.height()), img)
        finally:
            painter.end()
        return True

    def _open_external(self) -> None:
        import tempfile
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        path = Path(tempfile.gettempdir()) / f"health-summary-{self.period()[1]}.pdf"
        path.write_bytes(self.render_pdf())
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def section_titles(self) -> list[str]:
        return [s["title"] for s in self.build_report()["sections"]]


def reports_inspector(theme: Theme, con, screen) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    head("What this file is")
    insp.add_text("A summary from your own records for a clinician. It is not a "
                  "clinical opinion, and it says so on the page rather than in a "
                  "footer nobody reads.", "tiny", wrap=True)

    head("What it will contain")
    titles = screen.section_titles() if hasattr(screen, "section_titles") else []
    if not titles:
        insp.add_text("No sections selected.", "tiny")
    for t in titles:
        insp.add_text(f"· {t}", "tiny", wrap=True)

    head("What stays out")
    insp.add_text("Reproductive health, unless you turn it on and tick it "
                  "here. Deselected sections are named in the report so a reader can "
                  "tell the difference between 'nothing recorded' and 'not "
                  "included'.", "tiny", wrap=True)

    head("Where it goes")
    insp.add_text("The preview stays on this screen. Save as PDF writes a file on "
                  "this disk, and Print sends it to your printer. No upload, no "
                  "email, no share link.", "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
