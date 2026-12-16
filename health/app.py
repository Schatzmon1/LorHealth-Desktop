"""Desktop entry point: `personal-health` or `python -m health.app`.

Data locations follow each platform's convention, because "the correct user-data
location" is an acceptance criterion in the spec and not a detail:

    Windows   %LOCALAPPDATA%\\PersonalHealth
    macOS     ~/Library/Application Support/PersonalHealth
    Linux     $XDG_DATA_HOME/PersonalHealth  (~/.local/share/PersonalHealth)

The database, its WAL files and the local backups all live under that one
directory, so uninstalling the program never touches the record and a backup is
a single folder to copy.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from .paths import data_dir  # noqa: F401  (re-exported: health.app.data_dir)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="personal-health",
                                description="Local-only personal health record")
    p.add_argument("--db", help="database path (default: the platform data dir)")
    p.add_argument("--theme", choices=("light", "dark"), default="light")
    p.add_argument("--demo", action="store_true",
                   help="seed demo data on first run (for trying the app out)")
    p.add_argument("--person", help="open this person's records (by name) without asking")
    p.add_argument("--check", action="store_true",
                   help="build the window, report what loaded, and exit without "
                        "showing it — useful on a fresh machine")
    return p


def install_error_report(win, root: Path) -> None:
    """A button that hits a bug must not just do nothing. Qt swallows errors
    raised while handling a click, and the packaged app has no console, so the
    error is written to error.log in the data folder and named in the status
    line."""
    import traceback
    from datetime import datetime

    def report(kind, value, tb):
        text = "".join(traceback.format_exception(kind, value, tb))
        try:
            with open(root / "error.log", "a", encoding="utf-8") as fh:
                fh.write(f"\n--- {datetime.now().isoformat(timespec='seconds')} ---\n{text}")
        except OSError:
            pass
        try:
            win.status.say(f"Something went wrong: {kind.__name__}: {value}. "
                           f"Details were saved to error.log in {root}")
        except Exception:
            pass
        sys.__excepthook__(kind, value, tb)

    sys.excepthook = report


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    from . import guard
    guard.install()                      # no outbound networking, ever

    from PySide6.QtWidgets import QApplication
    from .db.connection import open_db
    from .ui.app import make_window, seed_demo, seed_demo_history
    from .ui import theme as th

    from . import paths
    root = paths.data_dir()
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    if app.style().name().lower() != "fusion":
        app.setStyle("Fusion")    # one look on every platform; colours come from the theme
    theme = th.LIGHT if args.theme == "light" else th.DARK

    from .services import people as PP
    from .ui.people import choose_at_start
    if args.db:                          # an explicit file: no people involved
        person = None
    elif args.person:
        person = next((p for p in PP.everyone()
                       if p.name.lower() == args.person.lower()), None)
        if person is None:
            print(f"no person called {args.person!r}", file=sys.stderr)
            return 2
    elif args.check:
        person = PP.last_used()
    else:
        person = choose_at_start(theme)
        if person is None:
            return 0

    while True:
        if person is not None:
            PP.open_person(person)
            folder = person.folder
        else:
            folder = root
        db_path = Path(args.db) if args.db else folder / "health.db"
        fresh = not db_path.exists()
        con = open_db(db_path)
        from .services import foodpack
        try:
            foodpack.ensure_pack(con, root)      # built-in food list; a no-op once loaded
        except Exception as exc:                 # the app must still open without it
            print(f"food list not loaded: {exc}", file=sys.stderr)
        if args.demo and fresh:
            seed_demo(con)
            seed_demo_history(con)
        con.close()

        win = make_window(args.theme, db_path, day=date.today(),
                          backup_directory=folder / "backups", person=person)
        count = win.con.execute("select count(*) from health_event").fetchone()[0]

        if args.check:
            print(f"data dir      {root}")
            print(f"person        {person.name if person else '(none: --db given)'}")
            print(f"database      {db_path} ({db_path.stat().st_size if db_path.exists() else 0} bytes)")
            print(f"backups       {folder / 'backups'}")
            print(f"schema        v{win.con.execute('PRAGMA user_version').fetchone()[0]}")
            print(f"events        {count}")
            print(f"network       blocked={guard.is_installed()}")
            print(f"window         {win.width()}x{win.height()} · {theme.name}")
            print("result        OK")
            return 0

        install_error_report(win, root)
        win.show()
        rc = app.exec()
        # "People" in the menu closes the window (backing up as usual) and
        # names whose records to open next
        nxt = getattr(win, "switch_to", None)
        win.deleteLater()
        if nxt is None:
            return rc
        person = nxt


if __name__ == "__main__":
    raise SystemExit(main())
