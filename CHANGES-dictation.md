# Fixes and dictated notes — 2026-12-12

## Fixes from the review of v5
- **Restore keeps the backup.** `maintenance.restore()` copies a verified backup
  into place (SQLite backup API) instead of moving it, moves any existing file
  aside, clears stale `-wal`/`-shm` files, and checks the restored copy.
- **Encryption key and copy settings live in the data folder.** They are now in
  `%LOCALAPPDATA%\PersonalHealth\vault` (see `health/paths.py`). Files from the
  old place, `~/.config/personal-health`, are copied in on first use and never
  moved or deleted. A key already in the new place is never overwritten.
- **"Association analysis" in Reports works.** Ticking it prints every food →
  symptom pair tested for the report period, with counts, the difference, its
  95% interval and the corrected q value. It is **off by default**: exploratory
  statistics do not go into a clinician handoff unless chosen. Before this the
  box printed nothing, so existing reports are unchanged.
- Cleanups: a duplicated line in `modules.apply_selection`, an `__import__`
  in `open_meds`, a stale `health/ui/app.py.orig` removed, README rewritten.
- **Tests run on Windows.** Linux-only tests are skipped with their reason
  (Unix permission bits, a tmpfs mount, `time.tzset`). The hard-kill test now
  really kills the child on Windows. The leftover-temp-file check looks in the
  real temp folder.

## New: Dictated notes
- `health/services/dictation.py` reads a transcript (`.txt`, `.md`, `.docx`,
  `.srt`, `.vtt`, or pasted text) into proposed entries: meals (through the
  same meal-sentence reader as Quick add), water, symptoms (with "x out of 10",
  and "no nausea" recorded as 0), medication doses (taken or skipped, misheard
  names matched and flagged), readings (weight, blood pressure, pulse, glucose,
  temperature, oxygen), activity (needs a duration) and sleep (needs bedtime and
  wake time, which may be in separate sentences).
- Times: said times, "an hour after lunch", "this morning", meal defaults, or
  the previous item's time. Every fallback is written on the entry.
- Transcripts that wrap lines mid-sentence, speaker labels, timestamps, fillers
  ("um", "you know") and summary headings ("Breakfast:", "Symptoms:") are
  handled.
- Nothing is invented. Unknown foods, unknown medications, exercise with no
  duration, sleep with no times and out-of-range readings are listed under
  "Not understood" with the reason.
- The preview screen (`health/ui/dictation.py`, menu: Dictated notes) shows
  each entry with the words it came from and its assumptions; only ticked
  entries are written. Writing reuses the phone import (`phone_sync.plan` and
  `apply` now take a `source`), so a second import of the same transcript is
  skipped and every entry has a `dictation:` provenance row and its sentence in
  its notes.
- Tests: `tests/test_dictation.py` (31 tests, against the real food list).

## New: "Say it" on the phone (app 1.1.0)
- A wide **Say it** button at the top of the phone app opens a large text box
  with the keyboard up: tap the keyboard's microphone and talk. The note is
  saved as one entry of type `say`, with its date and the time it was said, and
  can be edited or deleted like any other entry. `sw.js` cache bumped to
  `lor-health-v1.1.0` so installed phones pick up the change.
- On the PC, the phone import (`phone_sync.plan`) reads each spoken note with
  the dictation reader. A time not said in the note means the time it was said
  (a meal named in the note uses the time said only if it is within 2½ hours of
  that meal's usual time, so a breakfast recalled at 3 pm stays at 8 am).
- Each entry read from a note is mapped as `phone:<note id>~<n>`, so re-sending
  the phone's history skips it. Editing the note on the phone updates its
  entries and removes ones the note no longer mentions; deleting the note
  removes them all (soft delete, kept in the audit trail).
- The PC remembers which version of each note was reviewed (profile settings,
  `phone_said_reviewed`): sentences it could not read and entries left unticked
  are not offered again on every import, only after the note is edited.
- The Phone screen's preview shows "said: …" and the amber guesses under each
  entry that came from a note.
- A short bare list of foods ("coffee and a banana") is now read as a meal when
  every part matches a known food; anything else without "had"/"ate" stays
  unread.
- Tests: `tests/test_phone_say.py` (10 tests). Also tried in a browser at
  iPhone size: the button and form, the empty-note error, saving, editing, and a
  file locked by the phone app's own code opened and imported on the PC.

## Phone app on Android (app 1.1.1)
- The install banner and the Send to PC instructions now name the right
  buttons for the phone they run on: Safari's Share → Add to Home Screen on
  iPhone and iPad, Chrome's ⋮ → Add to Home screen / Install app on Android, and
  both on a computer. Where Chrome offers a one-tap install, an **Install**
  button appears in the banner.
- The PC's Phone screen describes installing on iPhone and Android, and warns
  that removing the app to update it deletes the entries on the phone.
- `sw.js` cache bumped to `lor-health-v1.1.1`.
- Tried in a browser at Android phone size (Pixel identity): banner and Send to
  PC text, the Install button with a simulated install offer, saving a Say it
  note, and the offline cache picking up the new version on the second open.
  Detection checked against iPhone Safari and Chrome, iPad (which reports
  itself as a Mac), Mac, Samsung Internet and Windows. Not tried on a real
  Android phone.

## Phone to PC with less effort (app 1.2.0)
- **Share menu on Android.** Chrome on Android shares only some file types,
  so Send to PC used to drop the file silently into Downloads. Now, when the
  binary `.lhp` cannot be shared, the phone shares the same locked bytes as a
  text file (`.lhp.txt`, base64 between `BEGIN/END LOR HEALTH FILE` lines).
  The encryption is unchanged; the PC reads both forms
  (`phone_sync.armor` / `dearmor`). A changed letter fails cleanly.
- If a phone still cannot share, the file goes to Downloads and the app now
  says so on screen with the steps to share it on, and keeps the entries
  counted as "not reached the PC yet" (it used to claim they had).
- **Inbox folder on the PC** (`health/services/inbox.py`, Phone screen): pick
  the folder phone files arrive in (Downloads for Quick Share, or a Google
  Drive / OneDrive folder). The app scans it and one level of subfolders for
  `lor-phone-*` files at start-up and every 2 minutes, badges **Phone** in the
  menu, and offers **Review it**. Only the newest new file is opened (each one
  holds the phone's whole history); older ones are marked done with it. A file
  is offered once, remembered by its SHA-256; files are never moved or
  deleted. "Not this one" stops offering a file. The app still never goes
  online: it only reads a folder on this disk.
- Tests now run with a private app-data folder each (`tests/conftest.py`), so
  no test reads or writes the real settings of whoever runs the suite.
- Tests: `tests/test_inbox.py` (18). Tried in the browser at Android size with
  Chrome's share rule simulated; the text file the phone produced was then
  found in a test inbox folder, opened and imported on the PC.

## Fix: "Could not make the file: Permission denied" on Android (app 1.2.1)
- Android refused the share because it is only allowed straight after a tap,
  and locking the file (deliberately slow key derivation) takes long enough
  for the tap on Send to PC to go stale; a double `.lhp.txt` extension may also
  have been refused. Send to PC now prepares the file and shows a **File ready**
  sheet; its **Share…** button opens the share menu on a fresh tap. The text
  form is named `lor-phone-<date>-<time>.txt`.
- If the phone still refuses, the sheet explains and offers **Save to Downloads
  instead**, with steps to share from the Files app; the entries stay counted
  as not yet sent. A small sheet bug that hid a second error message is fixed.
- Tried in the browser with Android's fresh-tap rule simulated (sharing without
  one fails with the same "Permission denied"): Share… on the sheet goes
  through; a phone that always refuses falls back to Downloads cleanly.

## Fixes from the first real phone import (13 Dec 2026)
Two spoken notes: a breakfast that lost its Cheerios and milk, and a lunch that
became "tuna salad" at 2 am.
- **"I am" is not a.m.** am/pm count only right after a number ("8 am").
- **Amounts are not times.** "about 2 oz", "approximately 2", "around 1 cup"
  are no longer read as clock times. "Lunch at 1" is 1 pm.
- **Fractions:** "1/4 cup" is a quarter cup (only before a unit, so "6/10" is
  untouched).
- **Run-on lists** (phone voice typing leaves out commas) are split wherever a
  new amount or number starts: "egg approximately 2 oz of lettuce about 1 oz of
  cheddar" becomes separate foods. "I am having" counts as eating.
- **"a bowl of"** is taken as 1 cup when the food has no bowl size, and says so
  (also in Quick add).
- **A food with extra words** ("shredded sharp cheddar cheese") is retried
  with fewer words and the match is named; its amount is kept.
- **Nothing silent:** a number said without a unit names the unit assumed, and
  words of a food that were not recognised are listed on the entry.
- **Deleted imports come back unticked:** an imported entry deleted on the PC
  is offered again on the next import, unticked and labelled.
- **Undo last import** (Phone screen): removes everything one import added
  (soft delete, audit trail kept), forgets that its spoken notes were reviewed,
  and puts the file back in the inbox, so the same file imports fresh. Each
  import records a batch id on its provenance rows.
- **Change the words…** (Phone preview): each spoken note shows its words with
  a button to correct them (a misheard "cans" for "and", a missing comma) and
  read it again before importing. Only the PC's copy changes.
- **Day screen:** once any meal was logged, only dinner and snack had empty
  slots. Now every usual meal not yet logged has one; a meal saved without a
  name counts for the slot its time suggests.
- Tests: `tests/test_import_fixes.py` (11), using the two real notes.

## Known limits
- Rules, not AI: roundabout phrasing is often not understood. It is then
  listed, never guessed.
- Portions not said use the meal reader's defaults, some of them odd ("1 inch"
  of a submarine sandwich for "a turkey sandwich"). They are shown as
  assumptions before Import.
- Audio files are not transcribed here. Use the recorder's transcript.

## Edit meal: date, time and slot changes can be saved

- Changing only the date, time or slot in **Edit meal** left the button on
  "No changes", so a meal could not be renamed from "meal" to "breakfast".
  The button now refreshes when any of the three changes, and the footer says
  "date, time or slot changed".
- An unnamed meal stays unnamed when only its foods are corrected (before, the
  placeholder "meal" was written as its slot).
- Tests: four new cases in `tests/test_edit_ui.py`.

## Medications not on the PC yet: added from the import

- Doses for a medication the PC does not have were refused ("add it under
  Medications first"). The phone import and Dictated notes now show a card
  listing each such medication with an editable name and a guessed kind
  (prescription, over the counter, supplement, vitamin). **Add** (or **Add
  all**) puts it on file as taken as needed, from the first day a dose was
  logged; its doses are then ticked and import. A schedule can be set later
  under Medications.
- A corrected name is remembered for the heard one ("Metropolol" -> Metoprolol),
  so the next file matches by itself.
- Spoken notes: "took my lisinopril", "took 500 mg of tylenol", "forgot my fish
  oil" become dose rows (with the amount when said) instead of "not understood".
  "took a walk", "took my blood pressure", "took my pills" do not.
- Spoken notes already imported once: entries left unticked stay out, but ones
  that could not be imported before (because the medication was missing) are
  offered again. Notes reviewed by an older version offer them unticked.
- Tests: `tests/test_unknown_meds.py` (19).

## People: several people's records on one PC

- New **People** item (menu and `/` palette): add, rename, open and delete
  people. Each person has a separate database, backups folder and settings
  (`vault\`: phone passphrase, inbox folder, aliases, off-machine copies).
- The first person is whoever used the app before: their files stay in the
  data folder. Others live in `people\<id>\`. Registry: `people.json`.
- Start-up: with one person, straight in; with more, a "Who is using Personal
  Health?" window. `--person NAME` opens someone directly; `--check` uses the
  last person opened.
- Switching closes the window (normal close-time backup) and reopens on the
  other person's records. The window title names the person.
- Delete: name must be typed; refuses the open person and the last person;
  keeps a final copy in `deleted people\` unless unticked.
- Code: `health/services/people.py`, `health/ui/people.py`,
  `paths.person_dir()`, `vault.config_dir()` follows the open person.
- Tests: `tests/test_people.py` (18).

## Phone app 1.3.1: Not sent yet, with bulk delete

- Send to PC tab: a **Not sent yet** list of every entry made on the phone and
  never sent, newest first, each with a tick box. **Select all / Select none**
  and **Delete selected (N)** delete several at once, after a confirmation, with
  Undo. Deleted ones are never sent. Changes to entries already on the PC are
  counted in a line underneath (changed or deleted from their day as before).
- The tab shows "Lor Health phone app, version 1.3.1" at the bottom, to check
  that an update reached the phone.
- Files changed: `mobile/index.html`, `app.js`, `style.css`, `sw.js`, `README.md`.

## Spoken medication lists

- "My medications …", "I take these meds: …", "Medications: …" (and a
  Medications: heading with bullets) are read as a list of medications to put
  on file, not as doses. Each item keeps its strength ("1500 mg", "0.375 g * 3")
  and "as needed". Run-together units are split ("10 mgelmo" -> 10 mg, elmo).
- They fill the Add box on the phone import and Dictated notes screens. Names
  already on file show as "already on your medications".
- Built-in list of ~350 common medication names (`health/domain/med_names.py`)
  offers a tap-to-use spelling suggestion when a heard name is close
  ("synthroyd" -> Synthroid?). Never applied by itself.
- Added from a list: as needed if said so, otherwise "taken regularly; set the
  times under Medications"; the strength is saved on the medication.
- A file with nothing left to import shows **Done** instead of a greyed Import,
  so it can be cleared from the inbox.
- Tests: 9 more in `tests/test_unknown_meds.py`, built on the spoken list above.

## Medications screen: one checklist, fewer jumps

- The top of the screen is a checklist of everything still to take that day:
  scheduled doses, plus "daily" medications with no set times (those added
  from the phone or a spoken list). Tick several (or Select all), set
  "taken at" if it was earlier, and press Taken (N) once. Skipped works on
  ticked scheduled doses. Clicking anywhere on a row ticks it.
- "Only when needed" medications sit below, with "last taken" for the day;
  tick and press Taken to record one. Select all leaves them alone.
- Add a medication and Change open a small window instead of a form at the
  bottom of the screen. A bad entry keeps the window open with the reason.
- "Your medications" folds away (folded by default with more than four) and
  "Changes over time" starts folded; the screen keeps its scroll position
  after recording.
- Fix: a medication saved without a strength broke My day, which showed as
  "unsupported format string passed to NoneType.__format__" when saving a
  meal in Quick add (the meal itself was saved).
- Tests: `tests/test_meds_checklist.py` (10).

## Period days from the phone (phone app 1.4.0)

- Phone: a **Period** button on Today, shown when "Track periods" is ticked on
  the Send to PC tab, or by itself once the PC's set-up file says
  Reproductive health is on. The form: date, flow (Spotting, Light, Medium,
  Heavy), the same symptom list as the PC (tap any), and a note. One entry per
  day: tapping Period on a day already logged opens that day to change it.
  Shown as "All day" in the lists.
- PC: phone entries of type `period` go to Reproductive health as that day's
  entry (a day already logged on the PC is replaced, the old values kept in
  the audit trail). Importing one turns Reproductive health on for tracking
  only; it stays out of reports until ticked on the Reports screen. Changes,
  deletions on the phone and Undo last import work as for other entries.
- The PC's set-up file for the phone now says whether Reproductive health is on.
- Fix: switching a section on or off did nothing on a database with no profile
  row yet.
- Tests: `tests/test_phone_period.py` (7).
