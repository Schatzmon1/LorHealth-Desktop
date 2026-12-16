# Personal Health

Privacy-first personal health record for one person on one Windows PC. A
PySide6 desktop app over a local SQLite database: meals, medications and doses,
symptoms, labs and documents, activity, sleep, clinical history, a review queue
for unconfirmed values, food-symptom pattern analysis, and a clinician PDF
report. An optional phone logger (`mobile/`) hands entries to the PC as a
passphrase-sealed file. No network calls, no accounts, no telemetry.

## Built data-first

Spec section 18: "The most important architectural decision is to build the data
foundation before building a large collection of screens." The screens sit on a
service layer with no Qt in it, so the CLI and the tests use the same code.

## Layout

    health/db/schema.sql        12-table SQLite schema (STRICT, FKs, triggers)
    health/db/connection.py     connection pragmas, migration, transactions
    health/domain/timeutil.py   local wall clock <-> UTC, DST edge cases flagged
    health/domain/units.py      conversion registry (values only, never ranges)
    health/domain/nutrition.py  nutrient snapshotting
    health/services/            meals, meds/regimens/doses, records, backup
    health/analytics/exposure.py day-level exposure analysis, FDR correction
    health/analytics/candidates.py which foods/symptoms have enough data to test
    health/reporting/report.py  builds the report's sections; pdf.py only prints them
    health/services/phone_sync.py  sealed phone <-> PC files, preview before import
    health/services/vault.py    encrypted off-machine copies
    health/ui/                  the desktop screens
    health/paths.py             the one data folder everything is written under
    health/cli.py               command line, same services as the GUI
    mobile/                     offline phone web app

## Guarantees enforced by the database, not by convention

- Logged nutrition is immutable. A correction creates a replacement item; the
  frozen vector cannot be edited in place (trigger).
- Regimens are dated versions. A dose change closes the old row and opens a new
  one, so "what was I taking on 2026-03-15" is a range query.
- A scheduled dose is never taken. `taken` requires a timestamp; `scheduled`
  forbids one.
- Reference ranges keep their original unit and are never converted.
- Unlogged days are missing data, not zero and not symptom-free.
- Provenance is append-only, one row per field per change, and doubles as the
  audit log.
- Hard deletes are blocked; records are voided/flagged with a reason.

## Run

On Windows (needs Python 3.11 or newer from python.org), in PowerShell or
Command Prompt, from the unzipped folder:

    py -m venv .venv
    .venv\Scripts\activate
    pip install -e ".[dev]"
    personal-health

`personal-health` opens the app on your own data (kept in
`%LOCALAPPDATA%\PersonalHealth`). To look around with sample data first, without
touching your own:

    personal-health --demo --db demo.db

Add `--theme dark` for the dark look. Next time, just run
`.venv\Scripts\activate` and `personal-health`. On macOS or Linux use
`python3 -m venv .venv` and `source .venv/bin/activate` instead.

Tests and the command-line demo:

    pytest
    python -m health.cli demo --db demo.db --pdf report.pdf

## Strict locality — one user, one machine, no network

This is a local application. There are no accounts, no sync, no
integrations, and no telemetry. Each database belongs to one person: `profile`
is constrained to a single row (`CHECK (profile_id = 1)`). Several people on
one PC each get **a separate database file** (see *People* below), so one
person's records can never mix with another's.

The constraint is enforced three ways rather than asserted in prose:

1. **Installed guard** — `health/guard.py` replaces `socket.socket` with a
   subclass that raises `NetworkBlocked` for `AF_INET`/`AF_INET6`, and denies
   `create_connection`, `getaddrinfo`, `gethostbyname` and
   `SSLContext.wrap_socket`. `make_window()` and `cli.main()` install it, so the
   real application runs guarded. `AF_UNIX` stays available: it is local IPC and
   never leaves the machine.
2. **Whole suite runs guarded** — `tests/conftest.py` installs the guard before
   any test, so the whole suite proves the app works with the network unreachable.
3. **Static scan** — `tests/test_locality.py` parses every module's AST and fails
   if any file except `health/guard.py` imports a networking library
   (`socket`, `ssl`, `http`, `urllib`, `requests`, `httpx`, `aiohttp`, …) or a
   Qt networking module (`QtNetwork`, `QtWebEngine`, `QtWebSockets`).

No integration adapters were written, because none will be built. The food
library is entered or imported manually; OCR, voice and barcode work is deferred
and, if ever added, must be local (`pytesseract`, `whisper.cpp`) to keep this
guarantee true.

Off-machine copies are AES-256-GCM ciphertext sealed to a local X25519
identity and verified by decrypting them from the destination. Nothing is sent
to a Genspark or third-party server; the only write is to a path the user chose.

## Dictated notes

**Dictated notes** (in the menu, or "Import dictated notes" in the `/` palette)
reads a transcript of a spoken day: a `.txt`, `.md`, `.docx` or `.srt` export
from a voice recorder such as a Plaud, or pasted text. Plain rules on this
computer turn it into meals, water, symptoms, doses, readings, activity and
sleep (`health/services/dictation.py`). Every entry is shown with the words it
came from and anything that was assumed, and sentences it could not read are
listed with the reason. Nothing is saved until you tick entries and press
Import. Importing the same transcript again skips what is already in.

Turning the audio into text happens in the recorder's own app. Plaud does that
on its own servers, so dictated health details leave this computer there.

## Where files live

Everything is under `%LOCALAPPDATA%\PersonalHealth` (macOS: `~/Library/
Application Support/PersonalHealth`; Linux: `~/.local/share/PersonalHealth`):
`health.db`, `backups\`, `error.log`, and `vault\` with the off-machine
copy settings and `identity.key`. **The identity key is the only thing that
opens the encrypted copies**: keep a copy of it somewhere other than this PC.
Builds before December 2026 kept `vault\` in `~/.config/personal-health`;
those files are copied (not moved) into the new place on first use.

## People

**People** in the menu (or the `/` palette) lists everyone set up on this PC.
Add a person by name; each gets their own folder with their own `health.db`,
`backups\` and `vault\` (phone passphrase, inbox folder, off-machine copies).
The first person's folder is the data folder itself, so records made before
people existed stay where they were; others are in `people\<id>\`.

- With one person the app opens straight to their records. With more, it asks
  who is using it each time it starts. `--person NAME` skips the question.
- **Open** on someone else closes the window the usual way (with its backup)
  and reopens on their records. The window title shows whose records are open.
- **Delete** asks for the name to be typed, refuses the person who is open
  and the last person, and by default keeps a final copy of the database in
  `deleted people\`.
- Anyone who can use this Windows account can open any person's records.
  The phone files stay locked with each person's passphrase.

## Running the tests on Windows

If pytest fails every test with `PermissionError` on
`AppData\Local\Temp\pytest-of-<you>`, that folder is locked on the machine,
not broken in the code. Point pytest somewhere else:

    pytest --basetemp %TEMP%\ph-pytest

A few tests are Linux-only (a SIGKILL crash test, file permission bits, a
tmpfs mount, `time.tzset`) and are skipped on Windows.

## Not implemented yet

OCR, photo and barcode capture, food catalogs beyond the bundled USDA list and
manual entry, interaction checking, reminders. Voice entry is Windows voice
typing (Win+H) into Log a meal. The Windows build in `packaging/` has not
been tried on a clean machine. Multi-device sync over a network is out of
scope by decision; the phone exchanges files only.
