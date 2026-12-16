# Review handoff

Everything here runs on **one machine with no network**. If a step needs the
internet, it is not part of this build and that is a finding, not a setup gap.

```bash
python3 -m pip install -e ".[dev]"        # PySide6, reportlab, pypdf, cryptography, pytest
python3 scripts/review_gate.py           # the whole gate, ~60 s
python3 scripts/review_gate.py --json    # same, machine-readable
python3 scripts/review_gate.py -k schema # one section
```

Exit code 0 means every hard check passed. `WARN` lines are **recorded defects**,
not passes — a warning that is ignored is how a gate becomes decoration.

---

## 1. What the gate already proves

| Section | Claim it tests | How it could fail |
|---|---|---|
| `suite` | 222 tests pass | counts read from a JUnit report, not scraped console output |
| `locality` (static) | no `socket`/`urllib`/`requests`/`http*`/`ssl` import anywhere under `health/` except `health/guard.py` | AST walk over every module |
| `locality` (runtime) | DNS, TCP connect and `connect_ex` all raise `NetworkBlocked` in <20 ms | live probes after `guard.install()` |
| `schema` | 31 invariants refuse to be violated | each probe attempts the violation and requires an abort |
| `migration` | a genuine v1 database upgrades to v3 with every row preserved and a safety copy written | builds v1 from the shipped DDL, then opens it |
| `report` | the PDF honours the exported section selection, names exclusions, contains no URL | reads the rendered PDF back with `pypdf` |
| `tokens` | no colour literals outside `theme.py` | regex sweep of `health/ui/` |

**Passing the gate is table stakes, not a review.** It tests the invariants the
author thought of. Your job is the ones they didn't.

## 2. Where to attack first

The invariants are load-bearing for clinical correctness. Try to defeat them:

1. **Snapshot immutability.** `trg_meal_item_snapshot_immutable` aborts updates to
   `nutrients_json, food_name_snapshot, brand_snapshot, quantity, unit, grams`.
   Can you change a logged meal's nutrition any other way? Look at
   `health/services/corrections.py` — it voids and inserts a replacement. Convince
   yourself the replacement's `superseded_by_item_id` cannot form a chain that
   hides a value from `v_daily_nutrient_totals`.
2. **Scheduled ≠ taken.** `dose_event` CHECKs: `taken*` requires `taken_at_utc`,
   `scheduled` forbids it, `skipped` forbids it. `meds.confirm_dose` derives
   `taken_late` by comparing instants. Break it with a DST-crossing confirmation
   (`America/Chicago`, 2026-03-08 or 2026-11-01) and see whether lateness is still
   computed correctly.
3. **Missing ≠ zero.** Every aggregate excludes rows rather than defaulting them.
   Look at `v_daily_nutrient_totals`, `v_activity_daily`, `v_sleep_daily` and the
   report's completeness paragraph. Search for `coalesce(..., 0)` — there should be
   none on a measured quantity.
4. **Reference ranges are never converted.** `measurement` enforces
   `ref_unit = unit`; `records.add_measurement` raises before that. Find a path
   that converts a range instead of a value.
5. **Append-only provenance.** Triggers block `UPDATE`/`DELETE`. The table was
   **rebuilt** in migration 002 to widen `record_table` — verify the rebuild did
   not drop the triggers (the gate does, but check the rebuild's copy semantics on
   a database with many rows).
6. **Nothing counts before confirmation.** `v_review_queue` unions seven sources.
   Insert an unverified row of each kind and confirm it appears; confirm that
   accepting writes a `verification` provenance row; confirm a rejected lab value
   is **not printed** in the PDF.
7. **Time and timezone.** `timeutil.resolve(parse_local(...), tz)` composes naive
   local → `Stamp`. Sleep stores `wake_local_date` explicitly because deriving a
   local date from a UTC instant uses the bedtime offset. Check a 23:30 bedtime on
   the night clocks change.

## 3. Deliberate absences — do not file these as bugs

| Missing | Why |
|---|---|
| OCR / text extraction | No local OCR engine bundled. `document.extraction_state` stays `none`; the review queue is wired but nothing produces unverified rows outside tests. |
| Device / health-platform import | Would require either a network call (blocked by design) or a file parser nobody wrote yet. |
| Voice, photos, barcode (§6.1 items 3–7) | Needs bundled models/decoders. |
| Windows `.exe` | `packaging/` contains a PyInstaller spec and `build_windows.ps1`, **never executed here** — cannot cross-compile from Linux. Phase 0's "launches on a clean Windows machine" is **unverified**. |
| Reproductive health | Schema reserves `event_type='reproductive'`; no table, no screen. Module reads "off" and stays out of reports. |
| Reminders / interaction checks | Both need either a scheduler or a drug database + network. |
| Touch / screen-reader pass | Steppers and the item × are 24–26 px. Not tested with assistive tech. |

## 4. Known defects (please confirm, then prioritise)

- **`health/ui/timeline.py:24–25` hardcodes event-type colours** (`#0b5f52`,
  `#2c5f9e`, `#8c2f39`, `#6b4c9e`, `#4a5a68`) instead of theme tokens. The gate
  reports this as `WARN`. Dark-mode contrast for those dots is unaudited.
- **`reports` screen: the `associations` checkbox does nothing.** The analysis
  renders PNG charts, not a report section. A control that promises output it
  cannot produce.
- **Report bytes are not reproducible** — ReportLab stamps a creation time.
- **No CSV / Excel export** despite §6.5 listing both. `report.build()` already
  returns section dicts suitable for it.
- **`Open original` (`records.doc_inspector`)** calls `QDesktopServices`, which is
  a no-op headless; behaviour on a real desktop is unverified.
- **`app.py::open_meds`** builds its `right_text` with `__import__('health.services.meds', ...)`.
  Works, ugly, should be a top-level import.
- **Period pickers do not validate** end ≥ start; the builder returns an empty
  report instead of an error.

## 5. Reading order

```
health/db/schema.sql                 702 lines — the contract; read before any service
health/db/migrations/00{2,3}*.sql    the two rebuilds; 002 rebuilds provenance
health/db/connection.py              migrate(), safety copy, FK check after each step
health/guard.py                      the network block; the only file allowed to import socket
health/services/*.py                 one module per domain; all writes go through tx()
health/analytics/{exposure,candidates}.py   the statistics — day-level, Newcombe CI, BH FDR
health/reporting/{report,pdf}.py     build() queries, render() only prints
health/ui/*.py                       screens; no SQL except in the services they call
tests/                               222 tests; test_locality.py is an AST scan, not a mock
```

## 6. Definition of done for this review

1. `python3 scripts/review_gate.py` exits 0 on your machine.
2. Every `WARN` above is either fixed or re-filed as accepted.
3. You have tried at least one input per numbered item in §2 and either defeated
   an invariant (report it — that is the valuable outcome) or confirmed it holds.
4. You have stated, in writing, which of §3 you consider acceptable to ship
   without and which block a first release.
