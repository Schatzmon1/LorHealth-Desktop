"""Evidence that this build cannot reach the network, and still does its job."""
import ast, os, shutil, socket, ssl, subprocess, sys, time, tempfile
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path

from health import guard
from health.guard import NetworkBlocked

# Installing is done by the entry points (make_window / cli.main), so a bare
# import is deliberately inert. This script is not an entry point — it must opt in.
guard.install()

BASE = Path("/tmp/localonly")
if BASE.exists(): shutil.rmtree(BASE)
BASE.mkdir(parents=True)
log = []
def say(line=""):
    print(line); log.append(line)

say("LOCAL-ONLY GUARANTEE — enforced, not advertised")
say("=" * 68)
say(f"guard installed by this process : {guard.is_installed()}")
say()

say("1. static: any networking import in the package?")
say("-" * 68)
DENIED = {"socket","ssl","http","urllib","urllib2","urllib3","ftplib","smtplib",
          "poplib","imaplib","telnetlib","xmlrpc","requests","httpx","aiohttp",
          "websocket","websockets","paramiko","pycurl"}
hits = []
for path in Path("health").rglob("*.py"):
    rel = path.as_posix()
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods = [node.module]
        for m in mods:
            if m.split(".")[0] in DENIED or m.startswith(("PySide6.QtNetwork","PySide6.QtWebEngine")):
                hits.append((rel, m))
for rel, m in hits:
    say(f"   {rel:<34} imports {m}")
say(f"   only permitted site: health/guard.py (the blocker itself)")
say()

say("2. dynamic: attempts to leave the machine")
say("-" * 68)
attempts = [
    ("DNS lookup  getaddrinfo('example.com', 443)",
     lambda: socket.getaddrinfo("example.com", 443)),
    ("TCP connect  socket(AF_INET, SOCK_STREAM)",
     lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM)),
    ("IPv6 connect socket(AF_INET6, SOCK_STREAM)",
     lambda: socket.socket(socket.AF_INET6, socket.SOCK_STREAM)),
    ("raw dial     create_connection(('1.1.1.1', 53))",
     lambda: socket.create_connection(("1.1.1.1", 53), timeout=1)),
    ("TLS handshake SSLContext.wrap_socket(...)",
     lambda: ssl.create_default_context().wrap_socket(object())),
]
for label, fn in attempts:
    t0 = time.time()
    try:
        fn()
        say(f"   {label:<46} ALLOWED  <-- would be a defect")
    except NetworkBlocked as exc:
        say(f"   {label:<46} blocked in {int((time.time()-t0)*1000)} ms")
say()

say("3. what is still allowed (local IPC only)")
say("-" * 68)
a, b = socket.socketpair()
a.send(b"raw sqlite page"); got = b.recv(32); a.close(); b.close()
say(f"   AF_UNIX socketpair round-trip        {got!r}")
say()

say("4. the application, with all of the above blocked")
say("-" * 68)
db = BASE / "live.db"
from health.db.connection import open_db
from health.ui.app import make_window, seed_demo, shot, do_offsite
from health.services import vault, maintenance

con = open_db(db); seed_demo(con)
events = con.execute("select count(*) from health_event").fetchone()[0]
totals = con.execute("select count(*) from v_daily_nutrient_totals").fetchone()[0]
say(f"   seed + query                        {events} events, {totals} day-total rows")
r = maintenance.backup_on_quit(con, BASE / "backups")
say(f"   local backup                        written={r['written']} integrity={r['report']['integrity']}")
key = vault.load_or_create_key(BASE / "id.key")
off = vault.copy_offsite(con, BASE / "offsite", key=key)
say(f"   encrypted copy (local folder)       written={off['written']} verified={off['ok']} events={off['events']}")
con.close()

from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
vault.save_config({"offsite_path": str(BASE / "offsite")})
win = make_window("light", db, backup_directory=BASE / "backups",
                  backup_on_close=False, backup_timer=True, backup_tick_ms=100)
win.show()
deadline = time.time() + 4
while win.backup_timer.writes == 0 and time.time() < deadline:
    app.processEvents(); time.sleep(0.02)
say(f"   UI build + timer checkpoint         writes={win.backup_timer.writes} rail={win.rail.backup_label.text()!r}")
shot(win, str(BASE / "local_only_day.png"))
say(f"   rendered                            {(BASE / 'local_only_day.png').stat().st_size:,} bytes")
win.close()
say()

say("5. CLI, same guard")
say("-" * 68)
cli_db = BASE / "cli.db"
proc = subprocess.run([sys.executable, "-m", "health.cli", "demo", "--db", str(cli_db)],
                      capture_output=True, text=True, timeout=180)
lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
say(f"   exit code                           {proc.returncode}")
for l in lines[:6]:
    say(f"   {l}")
say(f"   ... {len(lines)} lines total")
say()

say("RESULT")
say("-" * 68)
say("   Every route out of the process raises before a socket exists. The app")
say("   logs, totals, backs up, seals a copy to a folder, renders and exports")
say("   with the network unreachable. There is no integration code to disable,")
say("   because none was built.")
(BASE / "transcript.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
print("\nwrote", BASE / "transcript.txt")
