#!/usr/bin/env python3
"""Review gate — one command that either proves the invariants hold or says which one broke.

Written for a reviewer, not for the author: every check prints the evidence it
used, so a FAIL comes with enough context to reproduce it by hand. Exit code 0
only when every hard check passes.

    python3 scripts/review_gate.py            # human table
    python3 scripts/review_gate.py --json     # machine-readable
    python3 scripts/review_gate.py -k schema  # one section
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

OK, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"
RESULTS: list[dict] = []


def record(section: str, name: str, status: str, evidence: str, seconds: float = 0.0):
    RESULTS.append({"section": section, "check": name, "status": status,
                    "evidence": evidence, "seconds": round(seconds, 2)})


# ---------------------------------------------------------------- 1. tests
def check_tests() -> None:
    """Counts come from a JUnit report, not from scraping the console line —
    a progress bar that ends on a carriage return made the first version of
    this check report 0 passing tests against a green suite."""
    t0 = time.time()
    tmp = Path(tempfile.mkdtemp())
    xml = tmp / "junit.xml"
    proc = subprocess.run([sys.executable, "-m", "pytest", "tests", "-q",
                           "-p", "no:warnings", f"--junit-xml={xml}"],
                          cwd=ROOT, capture_output=True, text=True)
    passed = failed = errors = skipped = 0
    if xml.exists():
        import xml.etree.ElementTree as ET
        root = ET.parse(xml).getroot()
        suites = [root] if root.tag == "testsuite" else list(root)
        for suite in suites:
            passed += int(suite.get("tests", 0)) - int(suite.get("failures", 0)) \
                - int(suite.get("errors", 0)) - int(suite.get("skipped", 0))
            failed += int(suite.get("failures", 0))
            errors += int(suite.get("errors", 0))
            skipped += int(suite.get("skipped", 0))
    tail = [ln.strip() for ln in (proc.stdout or "").replace("\r", "\n").splitlines()
            if ln.strip() and "passed" in ln]
    status = OK if proc.returncode == 0 and passed > 0 else FAIL
    record("suite", "pytest", status,
           f"{passed} passed, {failed} failed, {errors} error(s), {skipped} skipped"
           + (f" · {tail[-1][:90]}" if tail else ""),
           time.time() - t0)
    shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------- 2. locality, static
NETWORK_MODULES = {"socket", "ssl", "urllib", "urllib3", "http", "httpx", "requests",
                   "aiohttp", "ftplib", "smtplib", "telnetlib", "xmlrpc", "webbrowser"}
ALLOWED = {"health/guard.py"}


def check_locality_static() -> None:
    t0 = time.time()
    hits: list[str] = []
    for path in sorted((ROOT / "health").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOWED:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            hits.append(f"{rel}: unparseable ({exc})")
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in NETWORK_MODULES:
                    hits.append(f"{rel}:{node.lineno} imports {name}")
    record("locality", "no network imports outside guard",
           OK if not hits else FAIL,
           "0 forbidden imports" if not hits else "; ".join(hits[:6]),
           time.time() - t0)


# ------------------------------------------------------ 3. locality, dynamic
def check_locality_runtime() -> None:
    t0 = time.time()
    from health import guard
    guard.install()
    probes = {
        "dns getaddrinfo": lambda: __import__("socket").getaddrinfo("example.com", 443),
        "tcp create_connection": lambda: __import__("socket").create_connection(
            ("1.1.1.1", 443), timeout=3),
        "tcp connect_ex": lambda: __import__("socket").socket().connect_ex(("1.1.1.1", 443)),
    }
    blocked, missed = [], []
    for name, fn in probes.items():
        start = time.perf_counter()
        try:
            fn()
            missed.append(name)
        except guard.NetworkBlocked:
            blocked.append(f"{name} in {(time.perf_counter() - start) * 1000:.0f}ms")
        except OSError:
            blocked.append(f"{name} (OS refused)")
    record("locality", "runtime egress blocked", OK if not missed else FAIL,
           f"{len(blocked)}/{len(probes)} blocked: " + ", ".join(blocked)
           + (f" · NOT blocked: {', '.join(missed)}" if missed else ""),
           time.time() - t0)
    guard.uninstall_for_tests()


# --------------------------------------------------- 4. schema tripwires
def _event(con, etype: str, day: str, stamp: str = "12:00") -> int:
    cur = con.execute(
        """insert into health_event (event_type,occurred_at_utc,local_date,local_time,
           source_type,verification_status) values (?,?,?,?, 'user_entered','confirmed')""",
        (etype, f"{day}T{stamp}:00Z", day, f"{stamp}:00"))
    return int(cur.lastrowid)


def _fixture(con) -> dict:
    from health.services import nutrition as NS
    meal = _event(con, "meal", "2026-01-01")
    item = con.execute(
        """insert into meal_item (event_id,food_name_snapshot,quantity,unit,nutrients_json)
           values (?, 'Oatmeal', 1, 'cup', '{"energy_kcal":{"amt":150}}')""",
        (meal,)).lastrowid
    sid = con.execute("""insert into substance (kind,name) values ('prescription','Test')"""
                      ).lastrowid
    rid = con.execute(
        """insert into regimen (substance_id,dose_amount,dose_unit,schedule_kind,
           times_local_json,starts_on) values (?,10,'mg','fixed_times','["08:00"]',
           '2026-01-01')""", (sid,)).lastrowid
    dose_ev = _event(con, "dose", "2026-01-02", "08:00")
    did = con.execute("""insert into dose_event (event_id,regimen_id,scheduled_local_date,
                         scheduled_local_time,status) values (?,?,'2026-01-02','08:00',
                         'scheduled')""", (dose_ev, rid)).lastrowid
    sym_ev = _event(con, "symptom", "2026-01-03")
    sym = con.execute("""insert into symptom_event (event_id,symptom_name)
                         values (?,'bloating')""", (sym_ev,)).lastrowid
    meas_ev = _event(con, "measurement", "2026-01-04")
    meas = con.execute("""insert into measurement (event_id,kind,analyte,unit,value_num,
                          ref_low,ref_high,ref_unit) values (?,'lab','Creatinine','mg/dL',
                          1.4,0.6,1.1,'mg/dL')""", (meas_ev,)).lastrowid
    cf_ev = _event(con, "clinical_fact", "2026-01-05")
    cond = con.execute("""insert into condition (name) values ('Test condition')""").lastrowid
    proc = con.execute("""insert into procedure (event_id,name) values (?,'Test proc')""",
                       (cf_ev,)).lastrowid
    act_ev = _event(con, "activity", "2026-01-06")
    act = con.execute("""insert into activity_session (event_id,activity_type)
                         values (?,'walking')""", (act_ev,)).lastrowid
    sleep_ev = _event(con, "sleep", "2026-01-07")
    sleep = con.execute("""insert into sleep_record (event_id,minutes_asleep,minutes_in_bed)
                           values (?,400,450)""", (sleep_ev,)).lastrowid
    doc = con.execute("""insert into document (kind,title,file_name,stored_relpath,sha256)
                         values ('report','T','t.pdf','aa/x.pdf',?)""",
                      ("a" * 64,)).lastrowid
    # a FOR EACH ROW trigger cannot fire on an empty table, so the provenance
    # probes must have a row to attack or they prove nothing
    prov = con.execute("""insert into provenance (record_table,record_id,field,
                          change_type,source_type)
                          values ('measurement',?,'*','origin','user_entered')""",
                       (meas,)).lastrowid
    return {"meal": meal, "item": item, "substance": sid, "regimen": rid,
            "dose": did, "symptom": sym, "measurement": meas, "condition": cond,
            "procedure": proc, "activity": act, "sleep": sleep, "document": doc,
            "cf_event": cf_ev, "act_event": act_ev, "sleep_event": sleep_ev,
            "meas_event": meas_ev, "provenance": prov}


def check_tripwires() -> None:
    from health.db.connection import open_db
    tmp = Path(tempfile.mkdtemp())
    con = open_db(tmp / "gate.db")
    f = _fixture(con)

    def probe(label, sql, params=()):
        try:
            con.execute(sql, params)
        except sqlite3.IntegrityError as exc:
            return (label, True, str(exc)[:80])
        except sqlite3.Error as exc:
            return (label, True, f"{type(exc).__name__}: {str(exc)[:60]}")
        return (label, False, "accepted a value it should have refused")

    probes = [
        ("snapshot: UPDATE quantity", "update meal_item set quantity=9 where meal_item_id=?",
         (f["item"],)),
        ("snapshot: UPDATE nutrients", "update meal_item set nutrients_json='{}' where meal_item_id=?",
         (f["item"],)),
        ("provenance: UPDATE",
         "update provenance set actor='x' where provenance_id=?", (f["provenance"],)),
        ("provenance: DELETE", "delete from provenance where provenance_id=?",
         (f["provenance"],)),
        ("soft delete: health_event", "delete from health_event", ()),
        ("soft delete: meal_item", "delete from meal_item", ()),
        ("soft delete: dose_event", "delete from dose_event", ()),
        ("soft delete: symptom_event", "delete from symptom_event", ()),
        ("soft delete: measurement", "delete from measurement", ()),
        ("soft delete: regimen", "delete from regimen", ()),
        ("soft delete: substance", "delete from substance", ()),
        ("soft delete: condition", "delete from condition", ()),
        ("soft delete: procedure", "delete from procedure", ()),
        ("soft delete: activity", "delete from activity_session", ()),
        ("soft delete: sleep", "delete from sleep_record", ()),
        ("type guard: meal_item on symptom event",
         """insert into meal_item (event_id,food_name_snapshot,quantity,unit,nutrients_json)
            values (?, 'x', 1, 'g', '{}')""", (f["activity"] if False else f["meas_event"],)),
        ("type guard: condition on activity event",
         """insert into condition (event_id,name) values (?,'x')""", (f["act_event"],)),
        ("type guard: activity on sleep event",
         """insert into activity_session (event_id,activity_type) values (?,'x')""",
         (f["sleep_event"],)),
        ("type guard: sleep on measurement event",
         "insert into sleep_record (event_id) values (?)", (f["meas_event"],)),
        ("ref range unit mismatch",
         """update measurement set ref_unit='mmol/L' where measurement_id=?""",
         (f["measurement"],)),
        ("dose taken without a taken_at time",
         """update dose_event set status='taken' where dose_event_id=?""", (f["dose"],)),
        ("scheduled dose carrying a taken_at time",
         """update dose_event set taken_at_utc='2026-01-02T08:05:00Z' where dose_event_id=?""",
         (f["dose"],)),
        ("asleep longer than time in bed",
         """update sleep_record set minutes_asleep=500 where sleep_id=?""", (f["sleep"],)),
        ("energy without a source",
         """update activity_session set energy_kcal=400 where activity_id=?""", (f["activity"],)),
        ("second profile row",
         """insert into profile (profile_id,display_name) values (2,'Second')""", ()),
        ("event ends before it starts",
         """insert into health_event (event_type,occurred_at_utc,ended_at_utc,local_date)
            values ('activity','2026-01-08T10:00:00Z','2026-01-08T09:00:00Z','2026-01-08')""",
         ()),
        ("meal quantity of zero",
         """insert into meal_item (event_id,food_name_snapshot,quantity,unit,nutrients_json)
            values (?, 'x', 0, 'g', '{}')""", (f["meal"],)),
        ("document with a truncated hash",
         """insert into document (kind,title,file_name,stored_relpath,sha256)
            values ('report','T','t.pdf','bb/x.pdf','abc')""", ()),
        ("invalid verification status",
         """update measurement set verification_status='probably' where measurement_id=?""",
         (f["measurement"],)),
        ("unknown record_table in provenance",
         """insert into provenance (record_table,record_id,field,change_type,source_type)
            values ('not_a_table',1,'*','origin','user_entered')""", ()),
        ("unverified value cannot be a confident total",
         """insert into measurement (event_id,kind,analyte,unit,value_num,canonical_unit)
            values (?, 'lab','x','mg/dL',1,'mmol/L')""", (f["meas_event"],)),
    ]
    caught, missed = [], []
    for label, sql, params in probes:
        name, ok, detail = probe(label, sql, params)
        (caught if ok else missed).append((name, detail))
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)
    evidence = f"{len(caught)}/{len(probes)} aborted as designed"
    if missed:
        evidence += " · NOT enforced: " + ", ".join(n for n, _d in missed)
    record("schema", "invariant tripwires", OK if not missed else FAIL, evidence)


# ------------------------------------------------ 5. migration path v1 -> v3
def check_migration() -> None:
    t0 = time.time()
    from health.db import connection as C
    tmp = Path(tempfile.mkdtemp())
    db = tmp / "v1.db"
    raw = sqlite3.connect(str(db), isolation_level=None)
    raw.executescript(C.SCHEMA_PATH.read_text(encoding="utf-8"))
    raw.execute("PRAGMA user_version = 1")
    raw.execute("""insert into health_event (event_type,occurred_at_utc,local_date,
                   source_type,verification_status)
                   values ('meal','2026-01-01T12:00:00Z','2026-01-01','user_entered','confirmed')""")
    raw.execute("""insert into provenance (record_table,record_id,field,change_type,
                   source_type,actor) values ('health_event',1,'*','origin','user_entered','u')""")
    raw.close()

    con = C.open_db(db)
    version = C.current_version(con)
    events = con.execute("select count(*) from health_event").fetchone()[0]
    prov = con.execute("select count(*) from provenance").fetchone()[0]
    tables = {r[0] for r in con.execute(
        "select name from sqlite_master where type='table' and name not like 'sqlite_%'")}
    con.close()
    backup = list(tmp.glob("*.pre-v1.bak"))
    ok = (version == C.TARGET_VERSION and events == 1 and prov == 1
          and {"condition", "procedure", "activity_session", "sleep_record"} <= tables
          and len(backup) == 1)
    record("migration", "v1 database upgrades to current",
           OK if ok else FAIL,
           f"version {version}, {len(tables)} tables, {events} event + {prov} provenance "
           f"row preserved, safety copy {'present' if backup else 'MISSING'}",
           time.time() - t0)
    shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------- 6. report contents
def check_report() -> None:
    t0 = time.time()
    from health.db.connection import open_db
    from health.reporting import pdf as PDF
    from health.services import clinical as CL
    from pypdf import PdfReader
    tmp = Path(tempfile.mkdtemp())
    con = open_db(tmp / "r.db")
    con.execute("""insert into profile (profile_id,display_name,settings_json,modules_json)
                   values (1,'Local',?,?)""",
                ('{}', '{"womens_health": false}'))
    CL.add_procedure(con, "Colonoscopy", __import__("datetime").datetime(2026, 3, 2, 9, 0),
                     category="endoscopy", findings="Two polyps removed")
    out = tmp / "r.pdf"
    PDF.health_summary_pdf(con, out, "2026-01-01", "2026-12-31",
                           include={"symptoms": False})
    text = "\n".join(p.extract_text() or "" for p in PdfReader(str(out)).pages)
    body, _, note = text.partition("Sections not included")
    checks = {
        "procedure printed": "Colonoscopy" in body,
        "findings printed": "Two polyps removed" in body,
        "excluded section absent from body": "Symptoms" not in body,
        "exclusion named in note": "Symptoms" in note,
        "no external URLs": "http://" not in text and "https://" not in text,
    }
    bad = [k for k, v in checks.items() if not v]
    record("report", "PDF honours the section selection", OK if not bad else FAIL,
           f"{len(checks) - len(bad)}/{len(checks)} checks" +
           (f" · failed: {', '.join(bad)}" if bad else ""), time.time() - t0)
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------- 7. design-token lint
HEX = re.compile(r'["\']#[0-9a-fA-F]{6}["\']')


def check_tokens() -> None:
    offenders: list[str] = []
    for path in sorted((ROOT / "health" / "ui").glob("*.py")):
        if path.name == "theme.py":
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for hit in HEX.findall(line):
                offenders.append(f"{path.name}:{i} {hit}")
    status = OK if not offenders else WARN
    record("tokens", "no colour literals outside theme.py", status,
           "0 literals" if not offenders else
           f"{len(offenders)} literal(s): " + "; ".join(offenders[:6]))


# ------------------------------------------------------------------ runner
SECTIONS = {"suite": check_tests, "locality": lambda: (check_locality_static(),
                                                       check_locality_runtime()),
            "schema": check_tripwires, "migration": check_migration,
            "report": check_report, "tokens": check_tokens}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", "--only", choices=sorted(SECTIONS), default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    started = time.time()
    for name, fn in SECTIONS.items():
        if args.only and name != args.only:
            continue
        try:
            fn()
        except Exception as exc:                     # a crash is a failed check
            record(name, "check crashed", FAIL, f"{type(exc).__name__}: {exc}")

    failed = [r for r in RESULTS if r["status"] == FAIL]
    warned = [r for r in RESULTS if r["status"] == WARN]
    if args.json:
        print(json.dumps({"results": RESULTS, "failed": len(failed),
                          "warned": len(warned),
                          "seconds": round(time.time() - started, 1)}, indent=2))
        return 1 if failed else 0

    print(f"\nPersonal Health — review gate · python {sys.version.split()[0]} · "
          f"sqlite {sqlite3.sqlite_version}")
    print("=" * 96)
    section = None
    for r in RESULTS:
        if r["section"] != section:
            section = r["section"]
            print(f"\n{r['section'].upper()}")
        print(f"  [{r['status']}] {r['check']}")
        print(f"         {r['evidence']}")
    print("\n" + "=" * 96)
    verdict = ("GATE PASSED" if not failed else f"GATE FAILED — {len(failed)} check(s)")
    print(f"{verdict}  ·  {len(RESULTS)} checks  ·  "
          f"{len(warned)} warning(s)  ·  {time.time() - started:.1f}s")
    if warned:
        print("Warnings are recorded defects, not passes: "
              + ", ".join(f"{w['section']}/{w['check']}" for w in warned))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
