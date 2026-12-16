"""Phone sync: locked files both ways, a previewed import, and re-imports that
never duplicate."""
from pathlib import Path

import pytest

from health.db.connection import open_db
from health.services import meds, nutrition as ns, phone_sync as PS
from health.services.foodpack import import_pack

PASS = "correct horse"
DATA = Path(__file__).parent / "data"
TZ = "America/Chicago"


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "h.db")
    yield c
    c.close()


def entry(eid, type_, data, date="2026-11-15", time="08:15", rev=1, deleted=False):
    return {"id": eid, "type": type_, "date": date, "time": time, "tz": TZ,
            "rev": rev, "deleted": deleted, "data": data}


def export(tmp_path, entries, name="e.lhp", iterations=20_000):
    p = tmp_path / name
    p.write_bytes(PS.seal({"format": "lor-phone", "version": 1, "device": "dev-1",
                           "entries": entries}, PASS, PS.KIND_EXPORT, iterations=iterations))
    return p


def live(con, type_):
    return con.execute("select count(*) from health_event where event_type=? and "
                       "deleted_at_utc is null", (type_,)).fetchone()[0]


def test_seal_roundtrip_and_wrong_passphrase(tmp_path):
    blob = PS.seal({"a": 1}, PASS, PS.KIND_SETUP, iterations=20_000)
    assert blob[:4] == b"LHP1" and blob[4:5] == b"S"
    assert PS.unseal(blob, PASS, PS.KIND_SETUP) == {"a": 1}
    with pytest.raises(PS.SyncError, match="Wrong passphrase"):
        PS.unseal(blob, "nope", PS.KIND_SETUP)
    with pytest.raises(PS.SyncError, match="other way"):
        PS.unseal(blob, PASS, PS.KIND_EXPORT)
    tampered = bytearray(blob)
    tampered[22] ^= 1            # iteration count is authenticated
    with pytest.raises(PS.SyncError):
        PS.unseal(bytes(tampered), PASS, PS.KIND_SETUP)
    with pytest.raises(PS.SyncError, match="not a file"):
        PS.unseal(b"hello world" * 10, PASS)


def test_every_kind_imports(con, tmp_path):
    sid = meds.add_substance(con, "Lisinopril", strength="10 mg")
    meds.start_regimen(con, sid, dose_amount=10, dose_unit="mg", times=["08:00"],
                       tz_name=TZ, starts_on="2026-11-01")
    custom = ns.upsert_food(con, "Oatmeal, cooked",
                            nutrients={"energy_kcal": {"amt": 71, "unit": "kcal"}},
                            servings=[{"label": "cup", "grams": 234}])
    entries = [
        entry("m1", "meal", {"meal": "breakfast", "items": [
            {"code": f"food:{custom}", "name": "Oatmeal", "quantity": 1, "unit": "cup"},
            {"code": None, "name": "Grandma's muffin", "quantity": 1, "unit": "serving",
             "kcal": 320}]}),
        entry("w1", "water", {"ml": 500}),
        entry("s1", "symptom", {"name": "Headache", "severity": 6, "note": "after coffee"}),
        entry("d1", "dose", {"name": "Lisinopril", "status": "taken"}, time="08:20"),
        entry("r1", "reading", {"kind": "bp", "value": 128, "value2": 82, "unit": "mmHg"}),
        entry("r2", "reading", {"kind": "weight", "value": 181.4, "unit": "lb"}),
        entry("a1", "activity", {"activity": "Walk", "minutes": 35, "intensity": "moderate"}),
        entry("z1", "sleep", {"bed_date": "2026-11-14", "bed_time": "22:40", "quality": 4},
              time="06:30"),
    ]
    payload = PS.read_export(export(tmp_path, entries), PASS)
    changes = PS.plan(con, payload)
    assert [c.action for c in changes].count("add") == 8, [(c.summary, c.problem) for c in changes]
    res = PS.apply(con, changes, device="dev-1")
    assert res["added"] == 8 and res["failed"] == 0, res["problems"]

    # oatmeal: 1 cup = 234 g of a 71 kcal/100 g food
    kcal = con.execute(
        """select sum(json_extract(mi.nutrients_json,'$.energy_kcal.amt'))
           from meal_item mi join health_event e on e.event_id=mi.event_id
           where e.event_subtype='breakfast'""").fetchone()[0]
    assert kcal == pytest.approx(71 * 2.34 + 320)
    assert live(con, "symptom") == 1 and live(con, "activity") == 1 and live(con, "sleep") == 1
    bp = con.execute("select analyte, value_num from measurement order by analyte").fetchall()
    assert [(r[0], r[1]) for r in bp] == [("Diastolic BP", 82), ("Systolic BP", 128),
                                         ("Weight", 181.4)]
    dose = con.execute("""select d.status, d.scheduled_local_time from dose_event d
                          where d.status='taken'""").fetchall()
    assert [(r[0], r[1]) for r in dose] == [("taken", "08:00")]
    # the muffin became the person's own food, reused next time
    assert con.execute("select count(*) from food where name=?",
                       ("Grandma's muffin",)).fetchone()[0] == 1


def test_reimport_is_a_no_op_then_update_then_delete(con, tmp_path):
    e = entry("s1", "symptom", {"name": "Nausea", "severity": 3})
    PS.import_file(con, export(tmp_path, [e]), PASS)
    again = PS.import_file(con, export(tmp_path, [e]), PASS)
    assert again["added"] == 0 and again["skipped"] == 1
    assert live(con, "symptom") == 1

    e2 = dict(e, rev=2, data={"name": "Nausea", "severity": 7})
    res = PS.import_file(con, export(tmp_path, [e2]), PASS)
    assert res["updated"] == 1 and live(con, "symptom") == 1
    sev = con.execute("""select s.severity from symptom_event s join health_event e
                         on e.event_id=s.event_id where e.deleted_at_utc is null""").fetchone()[0]
    assert sev == 7

    e3 = dict(e2, rev=3, deleted=True)
    res = PS.import_file(con, export(tmp_path, [e3]), PASS)
    assert res["deleted"] == 1 and live(con, "symptom") == 0
    # the audit trail keeps the history
    assert con.execute("select count(*) from symptom_event").fetchone()[0] == 2
    # and a deleted entry that never arrived is simply ignored
    ghost = entry("never", "water", {"ml": 250}, deleted=True, rev=2)
    assert PS.plan(con, {"entries": [ghost]}) == []


def test_bp_update_replaces_both_numbers(con, tmp_path):
    e = entry("r1", "reading", {"kind": "bp", "value": 140, "value2": 90})
    PS.import_file(con, export(tmp_path, [e]), PASS)
    PS.import_file(con, export(tmp_path, [dict(e, rev=2, data={"kind": "bp", "value": 120,
                                                                "value2": 80})]), PASS)
    rows = con.execute("""select m.analyte, m.value_num from measurement m join health_event e
                          on e.event_id=m.event_id where e.deleted_at_utc is null
                          order by m.analyte""").fetchall()
    assert [(r[0], r[1]) for r in rows] == [("Diastolic BP", 80), ("Systolic BP", 120)]


def test_unknown_medication_is_shown_not_guessed(con, tmp_path):
    e = entry("d1", "dose", {"name": "Mystery pill", "status": "taken"})
    changes = PS.plan(con, PS.read_export(export(tmp_path, [e]), PASS))
    assert changes[0].action == "cannot" and not changes[0].selected
    assert "Mystery pill" in changes[0].problem and "Medications" in changes[0].problem
    assert PS.apply(con, changes)["added"] == 0


def test_one_bad_entry_does_not_stop_the_rest(con, tmp_path):
    good = entry("s1", "symptom", {"name": "Cramp", "severity": 2})
    bad = entry("m1", "meal", {"meal": "lunch", "items": [
        {"code": "SR28:00000", "name": "?", "quantity": 1, "unit": "cup"}]})
    res = PS.import_file(con, export(tmp_path, [bad, good]), PASS)
    assert res["added"] == 1 and res["failed"] == 0
    assert "not in this PC's food list" in res["cannot"][0]
    assert live(con, "meal") == 0


def test_a_failure_while_writing_leaves_nothing_half_done(con, tmp_path, monkeypatch):
    e = entry("r1", "reading", {"kind": "bp", "value": 120, "value2": 80})
    changes = PS.plan(con, PS.read_export(export(tmp_path, [e]), PASS))
    real = PS.records.add_measurement
    calls = []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk hiccup")
        return real(*a, **kw)
    monkeypatch.setattr(PS.records, "add_measurement", flaky)
    res = PS.apply(con, changes)
    assert res["failed"] == 1 and live(con, "measurement") == 0
    assert con.execute("select count(*) from provenance where source_ref like 'phone:%'"
                       ).fetchone()[0] == 0


def test_pack_food_from_phone_matches_by_code(con, tmp_path):
    import_pack(con)
    code = con.execute("select source_code, servings_json from food where "
                       "name like 'Egg, whole, cooked, hard-boiled%'").fetchone()
    e = entry("m1", "meal", {"meal": "breakfast", "items": [
        {"code": code[0], "name": "Egg", "quantity": 100, "unit": "g"}]})
    res = PS.import_file(con, export(tmp_path, [e]), PASS)
    assert res["added"] == 1, res
    row = con.execute("select food_name_snapshot, grams from meal_item").fetchone()
    assert row[0].startswith("Egg, whole, cooked, hard-boiled") and row[1] == 100


def test_setup_file_for_the_phone(con, tmp_path):
    sid = meds.add_substance(con, "Metformin", strength="500 mg")
    meds.start_regimen(con, sid, dose_amount=500, dose_unit="mg", times=["08:00", "20:00"],
                       tz_name=TZ, starts_on="2026-11-01")
    ns.upsert_food(con, "Protein shake", basis_amount=1, basis_unit="serving",
                   nutrients={"energy_kcal": {"amt": 160, "unit": "kcal"}})
    out = tmp_path / "setup.lhp"
    res = PS.write_setup(con, out, PASS, TZ)
    assert res["meds"] == 1 and res["foods"] == 1
    data = PS.unseal(out.read_bytes(), PASS, PS.KIND_SETUP)
    assert data["meds"][0]["name"] == "Metformin"
    assert data["meds"][0]["times"] == ["08:00", "20:00"]
    assert data["foods"][0]["kcal"] == 160 and data["foods"][0]["code"].startswith("food:")


def test_file_made_by_the_phone_app_opens(con):
    """A real file from the phone app (WebCrypto), saved by the end-to-end run:
    proves the browser and Python agree on the format byte for byte."""
    sample = DATA / "phone_export_sample.lhp"
    if not sample.exists():
        pytest.skip("sample not generated")
    import_pack(con)      # the app loads the bundled food list on first start
    payload = PS.read_export(sample, "sample-passphrase")
    assert payload["format"] == "lor-phone" and payload["entries"]
    changes = PS.plan(con, payload)
    kinds = {c.entry["type"] for c in changes if c.action == "add"}
    assert {"meal", "water", "symptom", "reading"} <= kinds, [(c.summary, c.problem) for c in changes]
    res = PS.apply(con, changes)
    assert res["failed"] == 0, res["problems"]


def test_phone_screen_preview_and_import(con, tmp_path):
    from PySide6.QtWidgets import QApplication
    from health.ui import theme as th
    from health.ui.phone import PhoneScreen
    QApplication.instance() or QApplication([])
    said = []
    screen = PhoneScreen(th.LIGHT, con, TZ, say=said.append)
    path = export(tmp_path, [entry("s1", "symptom", {"name": "Dizzy", "severity": 4}),
                             entry("w1", "water", {"ml": 250})])
    changes = screen.load(path, PASS)
    assert len(screen.rows) == 2 and screen.import_btn.isEnabled()
    screen.rows[1].check.setChecked(False)      # untick one: it must stay out
    res = screen.do_import()
    assert res["added"] == 1 and live(con, "symptom") + live(con, "meal") == 1
    assert said[-1].startswith("From the phone: 1 added")
    assert len(changes) == 2
