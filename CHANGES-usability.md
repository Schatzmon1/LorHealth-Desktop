# Usability build and new look (2026-11-14)

Built on top of the review fixes (see CHANGES-review-fixes.md).
Suite: 274 passed, 1 skipped. `scripts/review_gate.py` passes with 0 warnings.
Tested on Linux only. Not yet run on Windows.

## Things you could not do before
- **Create a food.** In Quick add, an unknown food now offers "Add with
  nutrition…" (calories, protein, sodium, potassium per serving; blanks stay
  unknown, not zero) or "Log without nutrition". An empty database can log a meal.
- **Add, change and stop a medication.** Medications has an "Add a medication"
  form, plus Change and Stop on each one, and "Took one now" for as-needed meds.
- **Add a reading.** Readings & documents has an "Add a reading" form (weight,
  blood pressure as 120/80, glucose, temperature and so on).
- **Log water in one click** from My day (with Undo).

## Things that were broken or unconnected
- My day: Previous, Today, Next, "+ Record" and the meal "Add" buttons now work.
- Reports and Patterns are in the left menu. The menu highlights the screen you are on.
- The Reports "Export PDF…" button never worked (it passed the wrong argument). It
  now saves the PDF and opens it.
- Changing a medication twice in one day failed silently. Fixed, and stopping a
  medication removes today's unanswered doses.
- Going back to a screen you had already visited could leave the old screen showing.
- The time zone was hard-coded to America/Chicago. It now follows the computer.
- The hard-coded Targets panel is gone.

## New look
- One theme file (`health/ui/theme.py`) drives everything: warm off-white
  background, white rounded cards, dark navy menu, one blue accent, larger text.
- Plain wording throughout ("My day", "To review", "Readings & documents").
- Dark theme updated to match (`--theme dark`).

## Not built yet
- A Settings screen (daily targets, turning the lock off, choosing the theme in-app).
- Editing or deleting symptoms, activity and sleep after saving; a time picker for them.
- A starter food list, restore from a backup, and the Windows installer build.

# Update 2 (2026-11-14, later the same day)

Suite: 308 passed, 1 skipped. Review gate passes with 0 warnings. Linux only.

- **Reproductive health** is now a real section in the menu. It is off until you
  turn it on. It tracks flow, symptoms and notes per day and works out cycle
  day, usual cycle length and a rough range for the next period. It stays out
  of reports unless you tick it on the Reports screen. Turning it off hides the
  entries (Timeline included) without deleting them. Adds database migration 005.
- **Patterns** always opens now. When there is not enough logged it says what
  is missing and how far along you are, instead of doing nothing. The demo
  (`--demo` on a new database file) includes eight weeks of sample history so
  the charts have something to show. Headings are in plain language.
- **Built-in food list.** 8,789 everyday foods with nutrition (USDA Standard
  Reference, release 28, public domain) load on first start. Typing "2 eggs and
  toast" finds them, and each item has a "Not the right one?" chooser. Foods you
  add yourself and foods you have logged before always come first.
  Not included yet: the large brand-name list (see below).
- **Esc** closes Log a meal, Edit meal, Search and Help wherever the keyboard
  focus is. Clicking outside the panel closes it too.
- **Meals can be changed or deleted** from My day: each logged meal has an Edit
  button (amounts, time, meal type, remove an item, delete the meal).
- Fixed: the Save button in Log a meal showed as a blank white box; picking a
  food whose unit was not in the list crashed the row.

## Adding the brand-name list later
The USDA site could not be reached from the build machine. To add brands:
download "Branded Foods" (CSV) from https://fdc.nal.usda.gov/download-datasets,
unzip it, then run
`python scripts/build_food_pack.py <unzipped folder> --name brands --out food_pack_brands.json.gz`
and put the resulting file in `%LOCALAPPDATA%\PersonalHealth`. The app loads it
at the next start. This path has only been tested on a small sample file.

# Update 3 (2026-11-14, afternoon)

- Fixed: the Edit button on a meal did nothing when the meal used a unit or
  meal type the editor did not list (any food from the built-in list logged
  without "for breakfast" and so on). 310 tests pass.
- If a button ever hits a bug again, the status line now says so and the
  details are saved to `error.log` in `%LOCALAPPDATA%\PersonalHealth`.
- `packaging\build_windows.ps1` now uses `python -m pip` and `python -m PyInstaller`.

# Update 4 (2026-11-15)

- Merged the changes made on Jeff's PC on the morning of 2026-11-15:
  voice typing (Win+H) in Log a meal, and better understanding of typed meals
  ("2 eggs, white toast, coffee with creme and orange juice", OJ, half and half,
  a cup of / a glass of, everyday portions).
- Everything you enter can now be changed or deleted, not only meals:
  symptoms, readings and lab results, activity, sleep, conditions, procedures,
  dose answers, cycle days, documents and medications.
  - **My day:** every symptom and every answered dose has an Edit button.
  - **Timeline:** select any entry and press "Edit or delete".
  - **Symptoms, Activity, Sleep, Health history, Readings & documents:** select a
    row, then "Edit or delete" at the bottom of the right-hand panel.
  - **Medications:** answered doses have Change; each medication has
    "Edit / delete" (delete is for one added by mistake; Stop is for one you
    no longer take).
  - Delete asks a second time. A deleted entry leaves every screen and total
    and stays in the audit log; every edit keeps the old value there too.
  - A scheduled dose can't be deleted (it comes from the schedule); its
    "Clear answer" sets it back to not answered.
- Also includes the iPhone sync work (Phone screen, phone-import and phone-setup commands, mobile/ web app); see CHANGES-mobile.md.
- 351 tests pass; review gate 0 warnings.

# Update 5 (2026-11-16)

- Fixed: the packaged .exe showed "ModuleNotFoundError: No module named
  'unittest'" as soon as a chart was drawn (the Patterns screen, and the PDF
  report that embeds charts). Matplotlib imports `unittest` at import time via
  pyparsing, and `packaging/personal_health.spec` was excluding it. Removed
  `unittest` from the spec's excludes.
- Added `tests/test_packaging.py`: it blocks exactly the modules the spec
  excludes and imports the app's runtime modules, so excluding something the
  app needs fails a test here instead of only on the user's machine.
- Rebuild the .exe with:
  `python -m PyInstaller --clean --noconfirm packaging\personal_health.spec`
