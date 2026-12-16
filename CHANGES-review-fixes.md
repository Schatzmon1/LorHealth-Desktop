# Review fixes — 2026-11-14

These fix the findings in the adversarial review (numbers match the review doc).
Scope is personal use: clinical correctness and startup come first, distribution
hardening is left for later. Suite: 253 passed, 1 skipped (a root-only test).
`scripts/review_gate.py` passes with the same colour WARN as before.

## Critical
- **#1 Day screen Taken button.** For today it records the actual time and works
  out lateness. For an earlier day (back-filling) it uses the slot time and writes
  "back-filled … slot time used" to provenance, so the guess is visible. Each
  dose now uses its own regimen's time zone instead of a hard-coded Chicago.
- **#2 DST fall-back.** `timeutil.resolve` honours `fold`. The new
  `timeutil.stamp_at(instant, tz)` stamps a real instant with its true offset.
  `confirm_dose` uses it, so a dose taken in the repeated hour is stored at the
  right instant and marked late correctly. `confirm_dose()` with no time now
  means now, not the machine's wall clock read in another zone.
- **#3 Rejected or unconfirmed records.** New migration `004` rebuilds the views.
  Daily nutrition, activity and sleep count confirmed rows only. Clinical
  history and the report drop rejected conditions and procedures, and mark
  unconfirmed ones with †. Exposure analysis ignores unconfirmed meals.
- **#4 Per-serving foods.** A portion in grams is converted to servings using
  the food's serving weight. With no serving weight the app refuses the portion
  instead of guessing.
- **#5 Startup and packaging.** pyproject now declares PySide6 and matplotlib
  (pypdf for tests) and ships `db/migrations/*.sql`. The PyInstaller spec uses
  the new `packaging/launch.py`, anchors its paths on the spec file and bundles
  the migrations. A Linux build of the spec starts and passes `--check` at
  schema v4. **The Windows build is still untested.**

- **Window never appeared.** `health/ui/app.py` set Qt's platform to
  "offscreen" whenever it wasn't already set, so on a desktop the app ran with no
  visible window. The default is gone; the tests still choose offscreen themselves.

## High
- **#6** A quantity correction scales the values the item was logged with. It
  re-reads the catalog only when the unit changed and can't be related to the
  old portion, and the source says so. It also works after the food has been
  removed from the catalog.
- **#7** The meal edit sheet saves in one transaction: if one line is refused,
  nothing is saved.
- **#8** User text in the PDF is escaped, so `<…>` prints exactly as typed.
- **#9** A nutrient listed without an amount stays missing; it no longer counts
  as 0.
- **#11** The Activity and Sleep sections query the whole report period, instead
  of taking the 60 most recent days and filtering those. A period that ends
  before it starts is refused, and the Reports date picker no longer allows one.
- **#12** PRN doses are filed under their local day.
- **#13** Answering a dose a second time writes a `correction` with the old
  status and time. Symptoms, measurements and documents now write an `origin`
  provenance row.

## Medium
- **#15** A dose change withdraws the old regimen's unanswered slots from its
  start date on (soft delete plus provenance), and answered slots stay. Paused
  or discontinued substances, and paused regimens, no longer create doses.
- **#18** Moving a meal across a DST change updates its offset. Editing an event
  with no clock time no longer crashes. The generic editor refuses to move dose,
  sleep and activity dates, because their other dates would be left behind.
- **From the usability review:** scheduled doses were only ever created for the
  demo day. Opening a day (today or earlier) on the Day or Medications screen
  now creates its slots.

## Tests changed
- New: `tests/test_review_fixes.py` (32 tests, one per repro, including two that
  drive the real Day window).
- `test_review_all_domains.py::test_sleep_rejection_keeps_the_night_out_of_the_summary`
  asserted `== 1`, which was the bug its name says it guards against. It now
  asserts `== 0`.
- The version test accepts v3 or later. `test_unwritable_destination_is_reported`
  is skipped when run as root.

## Not changed (known, deferred)
Schema-level gaps that the app never uses (#14 unguarded meal_item columns, #19
NULL `ref_unit`), the locality guard's reach (#16), `maintenance.restore` (#17,
not wired to the UI), off-machine key export and restore (#10), the
same-day regimen fix and the 0-second late threshold (#15 I, #22), timeline
colours, and everything in the usability review except the missing dose slots.
