# Report redesign (v5, 2026-11-16)

The Report (health summary) now uses the new "Health Summary" design and can be
read on screen inside the app, saved as a PDF, or printed.

## What changed
- **New look** (`health/reporting/pdf.py`, rewritten): dark masthead with headline
  figures, a numbered index with page numbers (click to jump), numbered sections,
  symptom cards with a 0–10 severity bar, cycle-symptom tags, one-dot-per-day meal
  coverage, data-completeness table, provenance line and closing statement.
  Running header with the current section on later pages, "page n / N" footer.
- **On-screen preview** (`health/ui/reports.py`): the Reports screen shows the
  report itself (Qt PDF viewer) and refreshes as you change dates, sections or
  paper. Zoom with − / Fit width / Whole page / +.
- **Save as PDF…** writes exactly what the preview shows. It no longer pops the
  file open in another viewer, because it is already on screen.
- **Print…** opens the Windows print dialog (page range, copies, printer) and
  prints the same pages.
- **Paper**: Letter (US) or A4. Defaults to Letter when Windows is set to US
  measurements, A4 otherwise.
- Long tables (e.g. 90 days of nutrition or activity) flow across pages with the
  header row repeated.

## Offline
- No web fonts, scripts or links: the PDF uses fonts already on the PC
  (Calibri + Palatino Linotype on Windows, the design's Carlito/P052 are their
  open twins). The HTML mock-up's Cloudflare analytics tag was not carried over.
- Test `test_no_remote_references_or_scripts` checks the PDF has no http(s),
  URI or JavaScript entries.

## Data rules kept from before
- Deselected sections are named under "Sections not included"; excluded
  sections never appear in the body, masthead or index.
- Reproductive health only when the module is on and ticked.
- Rejected values are never printed; unconfirmed ones are marked †.

## Merged from the PC copy of v4
- The Patterns "Save or print…" button (patterns_export.py, correlate.py,
  save_patterns in app.py, tests/test_patterns_save.py) was on the PC but not in
  the v4 zip; v5 includes it. Its plain PDF helpers moved to
  `health/reporting/pdf_basic.py` (with the PC's Segoe UI / Arial font fallback).

## Packaging
- `packaging/personal_health.spec` builds on the unittest fix and adds
  `PySide6.QtPdf`, `PySide6.QtPdfWidgets` and `PySide6.QtPrintSupport`.

## Tests
- New: `tests/test_report_design.py` (layout text, page numbers, paper size,
  offline check, long tables, preview/save/print through the real screen).
- Updated: tests that looked for row labels now expect the design's capitals
  (e.g. "MEDICAL HISTORY"); `test_usability` expects Save not to open a viewer.
