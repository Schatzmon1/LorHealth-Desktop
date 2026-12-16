"""Command line interface: the same service layer the GUI will call."""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

from . import guard
from .db.connection import open_db
from .domain.timeutil import parse_local
from .services import maintenance, records
from .services import meds
from .services import nutrition as ns
from .analytics import exposure
from .reporting.pdf import health_summary_pdf

DEFAULT_TZ = "America/Chicago"


def cmd_init(a):
    con = open_db(a.db)
    v = con.execute("PRAGMA user_version").fetchone()[0]
    print(f"initialised {a.db} (schema v{v})")


def cmd_food(a):
    con = open_db(a.db)
    fid = ns.upsert_food(con, a.name, nutrients=json.loads(a.nutrients),
                         servings=json.loads(a.servings or "[]"), source_code=a.source,
                         source_version=a.source_version)
    print("food_id", fid)


def cmd_meal(a):
    con = open_db(a.db)
    items = []
    for spec in a.item:
        fid, qty, unit = spec.split(":")
        items.append({"food_id": int(fid), "quantity": float(qty), "unit": unit})
    print(json.dumps(ns.log_meal(con, parse_local(a.at), a.tz, items, subtype=a.subtype)))


def cmd_dose(a):
    con = open_db(a.db)
    meds.materialize_day(con, a.date)
    for row in meds.pending(con, a.date):
        print(dict(row))


def cmd_totals(a):
    con = open_db(a.db)
    t = ns.day_totals(con, a.date)
    print(f"{t['date']} - {t['meals_logged']} meal(s) recorded")
    for n in t["nutrients"]:
        print(f"  {n['display_name']:<22} {n['total_amount']:>9.1f} {n['unit']}")
    for m in t["unit_mismatches"]:
        print(f"  ! not totalled (unit {m['unit']} != canonical {m['expected_unit']}): "
              f"{m['nutrient_code']}")


def cmd_analyze(a):
    con = open_db(a.db)
    r = exposure.analyze(con, a.food, a.symptom, a.start, a.end, lag_hours=a.lag)
    print(f"{r.food} -> {r.symptom}, lag {r.lag_hours}h")
    print(f"  logged days      {r.logged_days}/{r.total_days} ({r.coverage_pct}% coverage)")
    print(f"  exposed days     {r.exposed_with}/{r.exposed_days} = {r.risk_exposed:.3f}")
    print(f"  unexposed days   {r.unexposed_with}/{r.unexposed_days} = {r.risk_unexposed:.3f}")
    print(f"  risk difference  {r.risk_diff:+.3f} (95% CI {r.ci_low:+.3f} .. {r.ci_high:+.3f})")
    print(f"  Fisher p         {r.p_value:.4f}")
    print(f"  classification   {r.level}")
    print(f"  {r.explanation}")
    if r.warnings:
        print("  warnings         " + ", ".join(r.warnings))


def cmd_pdf(a):
    con = open_db(a.db)
    path = health_summary_pdf(con, a.out, a.start, a.end)
    print("wrote", path)


def cmd_backup(a):
    con = open_db(a.db)
    print(json.dumps(maintenance.backup(con, a.to), indent=2))


def cmd_demo(a):
    """Seed ~6 weeks of synthetic data and prove the whole chain end to end."""
    con = open_db(a.db)
    food = ns.upsert_food(
        con, "Oatmeal, cooked", source_code="FDC:173944", source_version="2026-10",
        nutrients={
            "energy_kcal": {"amt": 71, "unit": "kcal", "basis": "db", "ref": "FDC:173944@2026-10"},
            "protein_g": {"amt": 2.5, "unit": "g", "basis": "db", "ref": "FDC:173944@2026-10"},
            "fiber_g": {"amt": 1.7, "unit": "g", "basis": "db", "ref": "FDC:173944@2026-10"},
            "sodium_mg": {"amt": 4, "unit": "mg", "basis": "db", "ref": "FDC:173944@2026-10"},
        }, servings=[{"label": "cup", "grams": 234}])
    toast = ns.upsert_food(
        con, "Toast, whole wheat", source_code="FDC:174928", source_version="2026-10",
        nutrients={"energy_kcal": {"amt": 250, "unit": "kcal", "basis": "db",
                                   "ref": "FDC:174928@2026-10"}},
        servings=[{"label": "slice", "grams": 28}])
    start = date(2026, 9, 1)
    for i in range(42):
        day = (start + timedelta(days=i)).isoformat()
        ate = i % 3 != 2                       # oatmeal on 2 of every 3 days
        if ate:
            ns.log_meal(con, parse_local(f"{day} 08:00"), DEFAULT_TZ,
                        [{"food_id": food, "quantity": 1, "unit": "cup"}], subtype="breakfast")
        else:
            ns.log_meal(con, parse_local(f"{day} 08:30"), DEFAULT_TZ,
                        [{"food_id": toast, "quantity": 2, "unit": "slice"}],
                        subtype="breakfast")
        if (ate and i % 3 == 0) or (not ate and i % 7 == 0):
            records.log_symptom(con, "Headache", parse_local(f"{day} 14:00"), DEFAULT_TZ,
                                severity=6 if ate else 3, category="headache")
    sid = meds.add_substance(con, "Lisinopril", strength="10 mg tablet")
    meds.start_regimen(con, sid, dose_amount=10, dose_unit="mg", times=["08:00"],
                       starts_on="2026-01-01", tz_name=DEFAULT_TZ)
    meds.materialize_day(con, "2026-10-01")
    for slot in ("08:00",):
        meds.log_dose(con, 1, parse_local(f"2026-10-01 {slot}"), DEFAULT_TZ,
                      status="taken", scheduled_date="2026-10-01", scheduled_time=slot,
                      amount_taken=10, unit_taken="mg")
    records.add_measurement(con, "Creatinine", 1.24, "mg/dL", parse_local("2026-10-02 09:00"),
                            DEFAULT_TZ, ref_low=0.6, ref_high=1.1, ref_text="0.60-1.10",
                            ref_unit="mg/dL", abnormal_flag="H", flag_source="reported",
                            lab_name="Example Lab", verification_status="unverified")
    print("seeded 42 days\n")
    cmd_analyze(argparse.Namespace(db=a.db, food="Oatmeal", symptom="Headache",
                                   start="2026-09-01", end="2026-10-12", lag=6))
    if a.pdf:
        print()
        cmd_pdf(argparse.Namespace(db=a.db, out=a.pdf, start="2026-09-01", end="2026-10-12"))


def _passphrase(a) -> str:
    import getpass
    import os
    return os.environ.get("HEALTH_PHONE_PASSPHRASE") or getpass.getpass("Passphrase: ")


def cmd_phone_import(a):
    from .services import phone_sync
    con = open_db(a.db)
    res = phone_sync.import_file(con, a.file, _passphrase(a))
    print(json.dumps(res, indent=2))


def cmd_phone_setup(a):
    from .services import phone_sync
    con = open_db(a.db)
    print(json.dumps(phone_sync.write_setup(con, a.out, _passphrase(a), a.tz), indent=2))


def build_parser():
    p = argparse.ArgumentParser(prog="health", description="Personal health records (local)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        s = sub.add_parser(name, **kw)
        s.add_argument("--db", default="health.db")
        s.set_defaults(func=fn)
        return s

    add("init", cmd_init)
    f = add("food-add", cmd_food)
    f.add_argument("--name", required=True)
    f.add_argument("--nutrients", required=True, help='JSON: {"sodium_mg":{"amt":36,"unit":"mg"}}')
    f.add_argument("--servings", help='JSON: [{"label":"cup","grams":245}]')
    f.add_argument("--source")
    f.add_argument("--source-version")

    m = add("meal-log", cmd_meal)
    m.add_argument("--at", required=True)
    m.add_argument("--tz", default=DEFAULT_TZ)
    m.add_argument("--subtype")
    m.add_argument("--item", action="append", required=True, help="food_id:qty:unit")

    d = add("doses", cmd_dose)
    d.add_argument("--date", required=True)

    t = add("totals", cmd_totals)
    t.add_argument("--date", required=True)

    an = add("analyze", cmd_analyze)
    an.add_argument("--food", required=True)
    an.add_argument("--symptom", required=True)
    an.add_argument("--start", required=True)
    an.add_argument("--end", required=True)
    an.add_argument("--lag", type=float, default=6.0)

    r = add("report", cmd_pdf)
    r.add_argument("--out", required=True)
    r.add_argument("--start", required=True)
    r.add_argument("--end", required=True)

    b = add("backup", cmd_backup)
    b.add_argument("--to", required=True)

    pi = add("phone-import", cmd_phone_import,
             help="import a locked file from the iPhone app (asks for the passphrase)")
    pi.add_argument("file")
    ps = add("phone-setup", cmd_phone_setup,
             help="write a locked file with medications and foods for the iPhone app")
    ps.add_argument("--out", required=True)
    ps.add_argument("--tz", default=DEFAULT_TZ)

    dm = add("demo", cmd_demo)
    dm.add_argument("--pdf")
    return p


def main(argv=None):
    guard.install()          # same guarantee for the command line
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":  # python -m health.cli
    main()
