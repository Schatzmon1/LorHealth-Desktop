"""Evidence for the off-machine copy: sealed, verified, restorable."""
import json, os, shutil, subprocess, sys, sqlite3
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path

from health.db.connection import open_db
from health.services import vault
from health.ui.app import seed_demo

BASE = Path("/tmp/offsite_demo")
MOUNT = Path("/tmp/offsite_demo/USB")     # tmpfs = a different filesystem
log = []
def say(line=""):
    print(line); log.append(line)

if BASE.exists():
    shutil.rmtree(BASE)
BASE.mkdir(parents=True)
MOUNT.mkdir(parents=True)
DB = BASE / "live.db"

say("OFF-MACHINE COPY — sealed, verified from the destination, restorable")
say("=" * 70)

subprocess.run(["sudo", "-n", "mount", "-t", "tmpfs", "-o", "size=48m", "tmpfs",
                str(MOUNT)], check=True)
try:
    con = open_db(DB); seed_demo(con)
    say(f"live database      {DB}  ({DB.stat().st_size:,} bytes)")
    say(f"events inside      {con.execute('select count(*) from health_event').fetchone()[0]}")
    say()

    say("1. destination honesty check")
    say("-" * 70)
    same = vault.destination_report(BASE / "plain_copies", DB)
    say(f"   same folder on this disk   verdict={same['verdict']}  same_device={same['same_device']}")
    say(f"      -> {same['note']}")
    other = vault.destination_report(MOUNT, DB)
    say(f"   mounted volume             verdict={other['verdict']}  same_device={other['same_device']}")
    say(f"      -> {other['note']}")
    say()

    key = vault.load_or_create_key()
    ifp = vault.identity_path()
    say("2. identity")
    say("-" * 70)
    say(f"   {ifp}  mode={oct(ifp.stat().st_mode)[-3:]}  fingerprint={vault.fingerprint(key)}")
    say("      this file is the secret: lose it and the vaults are unreadable")
    say()

    say("3. copy to the mounted volume")
    say("-" * 70)
    r = vault.copy_offsite(con, MOUNT)
    say(f"   wrote        {Path(r['path']).name}  ({r['bytes']:,} bytes sealed, "
        f"{r['plain_bytes']:,} bytes plain)")
    say(f"   sha256       {r['sha256'][:32]}…")
    say(f"   verified     integrity={r['integrity']}  fks={r['fk_violations']}  "
        f"events={r['events']}  schema v{r['user_version']}")
    say(f"   status       {vault.status_line(r)}")
    say()

    say("4. what is actually on the destination")
    say("-" * 70)
    for p in sorted(MOUNT.iterdir()):
        say(f"   {p.name:<32} {p.stat().st_size:>9,} bytes")
    blob = Path(r["path"]).read_bytes()
    say(f"   contains 'SQLite format 3'?   {b'SQLite format 3' in blob}")
    say(f"   contains 'Oatmeal'?          {b'Oatmeal' in blob}")
    say(f"   contains 'health_event'?     {b'health_event' in blob}")
    say(f"   first 8 bytes                {blob[:8].hex()}  (PHV1 + recipient key)")
    say()

    say("5. restore drill — delete the live database, rebuild from the vault")
    say("-" * 70)
    con.close()
    for suffix in ("", "-wal", "-shm"):
        Path(str(DB) + suffix).unlink(missing_ok=True)
    say(f"   live db exists?              {DB.exists()}")
    plain = vault.unseal(Path(r["path"]).read_bytes(), key)
    restored = BASE / "restored.db"
    restored.write_bytes(plain)
    back = open_db(restored)
    meals = back.execute("select count(*) from health_event where event_type='meal'").fetchone()[0]
    names = [row[0] for row in back.execute(
        "select distinct food_name_snapshot from meal_item order by 1")]
    integ = back.execute("PRAGMA integrity_check").fetchone()[0]
    say(f"   restored                     {restored.name}  integrity={integ}")
    say(f"   meals recovered              {meals}")
    say(f"   food names                   {', '.join(names)}")
    back.close()
    say()
    say("6. tamper check on the real file")
    say("-" * 70)
    broken = bytearray(blob); broken[-5] ^= 0xFF
    tampered = BASE / "tampered.phv"
    tampered.write_bytes(bytes(broken))
    try:
        vault.verify_vault(tampered, key)
    except ValueError as exc:
        say(f"   flipped one bit -> rejected: {exc}")
    say()
    say("RESULT: the copy is ciphertext, verified where it landed, and restores")
    say("        to a working database. 'Off-machine' means a different")
    say("        filesystem; whether it is a different machine is not knowable")
    say("        from inside this process.")
finally:
    subprocess.run(["sudo", "-n", "umount", str(MOUNT)], capture_output=True)

(BASE / "transcript.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
print("\nwrote", BASE / "transcript.txt")
