import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import sqlite3

REPO = Path(__file__).resolve().parents[1]

CHILD = textwrap.dedent('''
    import json, os, signal, sys
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, {repo!r})
    from PySide6.QtWidgets import QApplication
    from health.db.connection import open_db
    from health.ui.app import make_window, seed_demo

    db, backups = {db!r}, {backups!r}
    app = QApplication([])
    con = open_db(db)
    seed_demo(con)
    con.close()                      # the app opens it; seed is setup only

    win = make_window("light", db, backup_directory=backups,
                      backup_on_close=False,   # <- no closeEvent hook exists
                      backup_tick_ms=100, backup_min_minutes=0)
    win.show()
    writes = []
    win.backup_timer.written.connect(writes.append)

    import time
    deadline = time.time() + 10
    while not writes and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)

    print(json.dumps({{
        "writes": len(writes),
        "path": writes[0]["path"] if writes else None,
        "pid": os.getpid(),
        "window_visible": win.isVisible(),
    }}), flush=True)

    # SIGKILL on POSIX; on Windows os.kill with any other number is
    # TerminateProcess, which is just as abrupt: no atexit, no closeEvent, no flush
    os.kill(os.getpid(), getattr(signal, "SIGKILL", 9))
''')


def test_snapshot_survives_a_hard_kill(tmp_path):
    db = tmp_path / "live.db"
    backups = tmp_path / "backups"
    script = tmp_path / "child.py"
    script.write_text(CHILD.format(repo=str(REPO), db=str(db), backups=str(backups)))

    proc = subprocess.run([sys.executable, str(script)], capture_output=True,
                          text=True, timeout=120)
    # killed, not closed: nothing in the process got to run cleanup
    # (POSIX reports a signal as a negative code, Windows the exit code as given)
    killed = -signal.SIGKILL if hasattr(signal, "SIGKILL") else 9
    assert proc.returncode == killed, proc.stderr
    info = json.loads(proc.stdout.strip().splitlines()[-1])
    assert info["writes"] >= 1, "the timer wrote nothing before the kill"
    assert info["window_visible"] is True

    snap = Path(info["path"])
    assert snap.is_file() and snap.stat().st_size > 0

    con = sqlite3.connect(f"file:{snap}?mode=ro", uri=True)
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert con.execute("select count(*) from health_event").fetchone()[0] > 0
    finally:
        con.close()
