"""Evidence: a snapshot lands from a session that is killed, not closed."""
import os, json, shutil, signal, subprocess, sys, textwrap, sqlite3
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path

REPO = Path(__file__).resolve().parent
OUT = Path("/tmp/killdemo")
if OUT.exists():
    shutil.rmtree(OUT)
OUT.mkdir(parents=True)
DB, BAK = OUT / "live.db", OUT / "backups"

CHILD = textwrap.dedent('''
    import json, os, signal, sys, time
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, {repo!r})
    from PySide6.QtWidgets import QApplication
    from health.db.connection import open_db
    from health.ui.app import make_window, seed_demo

    db, backups = {db!r}, {backups!r}
    app = QApplication([])
    con = open_db(db); seed_demo(con); con.close()

    win = make_window("light", db, backup_directory=backups,
                      backup_on_close=False,      # no quit hook, by construction
                      backup_tick_ms=100, backup_min_minutes=0)
    win.show()
    seen = []
    win.backup_timer.written.connect(seen.append)
    deadline = time.time() + 10
    while not seen and time.time() < deadline:
        app.processEvents(); time.sleep(0.02)
    print(json.dumps({{"writes": len(seen), "path": seen[0]["path"] if seen else None,
                      "pid": os.getpid(), "events": seen[0]["report"]["events"] if seen else 0}}),
          flush=True)
    os.kill(os.getpid(), signal.SIGKILL)        # no atexit, no closeEvent
''')

log = []
def say(line=""):
    print(line)
    log.append(line)

say("HARD-KILL DEMO — the app never runs closeEvent")
say("=" * 62)
say(f"database      {DB}")
say(f"backup dir    {BAK}")
say(f"exists before {BAK.exists()}")
say()

child = OUT / "child.py"
child.write_text(CHILD.format(repo=str(REPO), db=str(DB), backups=str(BAK)))
say(f"spawning pid  (offscreen window, timer tick 100 ms)")
proc = subprocess.run([sys.executable, str(child)], capture_output=True, text=True, timeout=180)
info = json.loads(proc.stdout.strip().splitlines()[-1])
say(f"child exit    {proc.returncode}  ({'SIGKILL' if proc.returncode == -signal.SIGKILL else 'NOT KILLED'})")
say(f"child wrote   {info['writes']} checkpoint(s) while the window was open")
say(f"protected     {info['events']} events at kill time")
say()

say("independent verification (fresh process, read-only)")
say("-" * 62)
snap = Path(info["path"])
con = sqlite3.connect(f"file:{snap}?mode=ro", uri=True)
integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
fks = con.execute("PRAGMA foreign_key_check").fetchall()
events = con.execute("select count(*) from health_event").fetchone()[0]
meals = con.execute("select count(*) from health_event where event_type='meal'").fetchone()[0]
prov = con.execute("select count(*) from provenance").fetchone()[0]
ver = con.execute("PRAGMA user_version").fetchone()[0]
con.close()
say(f"file          {snap.name}  ({snap.stat().st_size:,} bytes)")
say(f"integrity     {integrity}")
say(f"foreign keys  {len(fks)} violation(s)")
say(f"events        {events}   (meals {meals}, provenance rows {prov})")
say(f"schema        user_version {ver}")
say()

say("directory after the kill")
say("-" * 62)
for p in sorted(BAK.glob("health-*.db")):
    say(f"  {p.name}   {p.stat().st_size:,} bytes")
say(f"  {len(list(BAK.iterdir()))} file(s) total")
say()
say("no closeEvent ran, no atexit, no stderr from the child:")
say(f"  stderr: {proc.stderr.strip() or '(empty)'}")

(OUT / "transcript.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
print("\nwrote", OUT / "transcript.txt")
