"""Bootstrap, demo seed, day refresh, and the headless screenshot harness."""
from __future__ import annotations

import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# (no QT_QPA_PLATFORM default here: forcing a headless Qt platform hid the real window;
#  the tests set it themselves in tests/conftest.py)

from zoneinfo import ZoneInfo  # noqa: E402

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import (QApplication, QFileDialog,  # noqa: E402
                               QVBoxLayout)

from ..db.connection import open_db  # noqa: E402
from .. import guard  # noqa: E402
from ..domain import parser as P  # noqa: E402
from ..domain.timeutil import parse_local, parse_utc  # noqa: E402
from ..services import meds, records, undo  # noqa: E402
from ..services.maintenance import backup_on_quit  # noqa: E402
from ..services import nutrition as ns  # noqa: E402
from . import theme as th  # noqa: E402
from .day import (PLANNED_MEALS, DayModel, DayView, DoseRowData,  # noqa: E402
                  MealRowData, day_inspector)
from . import shortcuts as SC  # noqa: E402
from .backup_timer import BackupTimer, status_line  # noqa: E402
from .correlate import PatternView  # noqa: E402
from .edit import EditMealPanel  # noqa: E402
from .timeline import TimelineScreen  # noqa: E402
from .help import HelpSheet  # noqa: E402
from .lock import IdleLock  # noqa: E402
from .palette import Command, SearchPalette  # noqa: E402
from .quickadd import Overlay, QuickAddPanel  # noqa: E402
from .shell import Inspector, MainWindow, TopBar  # noqa: E402

def local_tz_name(default: str = "America/Chicago") -> str:
    """This computer's time zone as a name Python understands.

    Qt knows the zone on every platform, including Windows where Python does
    not. If the name cannot be used, the default applies.
    """
    try:
        from PySide6.QtCore import QTimeZone
        name = bytes(QTimeZone.systemTimeZoneId()).decode("ascii", "ignore")
        if name and name.upper() not in ("UTC", "ETC/UTC"):
            ZoneInfo(name)
            return name
    except Exception:
        pass
    return default


TZ = local_tz_name()
DEMO_DAY = date(2026, 11, 13)


def seed_demo_history(con, end_day: date = DEMO_DAY, days: int = 56) -> None:
    """Eight weeks of sample meals and symptoms before the demo week, so the
    Patterns screen has something to chart. Only the `--demo` launcher calls
    this; the test fixtures keep the small, exact demo set."""
    import random
    rng = random.Random(7)
    row = con.execute("select food_id from food where name='Oatmeal, cooked'").fetchone()
    oat = row["food_id"] if row else ns.upsert_food(
        con, "Oatmeal, cooked", nutrients={"energy_kcal": _nut(71, "kcal", "demo")},
        servings=[{"label": "cup", "grams": 234}])
    toast = ns.upsert_food(
        con, "Toast, whole wheat",
        nutrients={"energy_kcal": _nut(250, "kcal", "demo"),
                   "sodium_mg": _nut(320, "mg", "demo")},
        servings=[{"label": "slice", "grams": 28}])
    cheese = ns.upsert_food(
        con, "Cheddar cheese",
        nutrients={"energy_kcal": _nut(403, "kcal", "demo"),
                   "protein_g": _nut(25, "g", "demo"),
                   "sodium_mg": _nut(621, "mg", "demo")},
        servings=[{"label": "slice", "grams": 28}])
    for back in range(days + 7, 7, -1):          # stops before the demo week
        if back % 13 == 0:
            continue                             # a few days with nothing logged
        iso = (end_day - timedelta(days=back)).isoformat()
        ate_oat = rng.random() < 0.45
        ns.log_meal(con, parse_local(f"{iso} 07:45"), TZ,
                    [{"food_id": oat if ate_oat else toast, "quantity": 1,
                      "unit": "cup" if ate_oat else "slice"}], subtype="breakfast")
        ate_cheese = rng.random() < 0.35
        if ate_cheese:
            ns.log_meal(con, parse_local(f"{iso} 12:20"), TZ,
                        [{"food_id": cheese, "quantity": 1, "unit": "slice"}],
                        subtype="snack")
        ns.log_meal(con, parse_local(f"{iso} 18:45"), TZ,
                    [{"food_id": toast, "quantity": 2, "unit": "slice"}],
                    subtype="dinner")
        if rng.random() < (0.6 if ate_cheese else 0.08):
            records.log_symptom(con, "Bloating", parse_local(f"{iso} 15:10"), TZ,
                                severity=rng.choice([3, 4, 5]))
        if rng.random() < 0.15:
            records.log_symptom(con, "Headache", parse_local(f"{iso} 20:30"), TZ,
                                severity=rng.choice([3, 4, 5, 6]))


def _nut(amt, unit, ref):
    return {"amt": amt, "unit": unit, "basis": "db", "ref": ref}


def seed_demo(con, day: date = DEMO_DAY) -> None:
    """Deterministic demo data behind the Day screen. Idempotent."""
    if con.execute("select count(*) from health_event").fetchone()[0]:
        return
    con.execute(
        """insert or replace into profile (profile_id, display_name, birth_year,
           sex_at_birth, settings_json, modules_json)
           values (1,'Local profile',1968,'female',?,?)""",
        ('{"meal_slots":["breakfast","lunch","dinner","snack"],'
         '"priority":["sodium_mg","potassium_mg","phosphorus_mg","protein_g"]}',
         '{"womens_health": false}'))

    oat = ns.upsert_food(
        con, "Oatmeal, cooked", source_code="FDC:173944", source_version="2026-10",
        nutrients={"energy_kcal": _nut(71, "kcal", "FDC:173944@2026-10"),
                   "protein_g": _nut(2.5, "g", "FDC:173944@2026-10"),
                   "fiber_g": _nut(1.7, "g", "FDC:173944@2026-10"),
                   "sodium_mg": _nut(4, "mg", "FDC:173944@2026-10"),
                   "potassium_mg": _nut(70, "mg", "FDC:173944@2026-10")},
        servings=[{"label": "cup", "grams": 234}])
    coffee = ns.upsert_food(
        con, "Coffee, brewed", source_code="FDC:171890", source_version="2026-10",
        nutrients={"energy_kcal": _nut(1, "kcal", "FDC:171890@2026-10"),
                   "protein_g": _nut(0.3, "g", "FDC:171890@2026-10"),
                   "sodium_mg": _nut(2, "mg", "FDC:171890@2026-10"),
                   "potassium_mg": _nut(49, "mg", "FDC:171890@2026-10")},
        servings=[{"label": "cup", "grams": 237}])
    salad = ns.upsert_food(
        con, "Chicken salad, deli", brand="Example Deli", kind="label",
        source_code="label:2026-10", source_version="2026-10",
        nutrients={"energy_kcal": _nut(210, "kcal", "label@2026-10"),
                   "protein_g": _nut(22.2, "g", "label@2026-10"),
                   "fiber_g": _nut(1.1, "g", "label@2026-10"),
                   "sodium_mg": _nut(480, "mg", "label@2026-10"),
                   "potassium_mg": _nut(850, "mg", "label@2026-10")})
    water = ns.upsert_food(con, "Water", kind="custom", basis_unit="mL",
                           nutrients={"fluid_ml": _nut(100, "mL", "custom")},
                           servings=[{"label": "glass", "grams": 250}])

    for back in range(1, 7):
        d = (day - timedelta(days=back)).isoformat()
        ns.log_meal(con, parse_local(f"{d} 08:00"), TZ,
                    [{"food_id": oat, "quantity": 1, "unit": "cup"}],
                    subtype="breakfast")

    iso = day.isoformat()
    ns.log_meal(con, parse_local(f"{iso} 08:15"), TZ,
                [{"food_id": oat, "quantity": 1, "unit": "cup"},
                 {"food_id": coffee, "quantity": 1, "unit": "cup"}],
                subtype="breakfast")
    ns.log_meal(con, parse_local(f"{iso} 12:40"), TZ,
                [{"food_id": salad, "quantity": 250, "unit": "g"}], subtype="lunch")
    for clock, ml in (("10:20", 250), ("13:10", 250), ("16:00", 450)):
        ns.log_meal(con, parse_local(f"{iso} {clock}"), TZ,
                    [{"food_id": water, "quantity": ml, "unit": "mL"}],
                    subtype="water")

    amlo = meds.add_substance(con, "Amlodipine", strength="5 mg tablet",
                              prescriber="Example Clinic")
    rid = meds.start_regimen(con, amlo, dose_amount=5, dose_unit="mg",
                             times=["08:00", "20:00"], starts_on="2026-01-01",
                             tz_name=TZ)
    ibu = meds.add_substance(con, "Ibuprofen", kind="otc", strength="200 mg tablet")
    ibu_rid = meds.start_regimen(con, ibu, dose_amount=200, dose_unit="mg",
                                 schedule_kind="prn",
                                 prn_instructions="as needed for pain",
                                 starts_on="2026-01-01", tz_name=TZ)

    meds.materialize_day(con, iso)
    meds.log_dose(con, rid, parse_local(f"{iso} 08:07"), TZ, status="taken",
                  scheduled_date=iso, scheduled_time="08:00",
                  amount_taken=5, unit_taken="mg")
    meds.log_dose(con, ibu_rid, parse_local(f"{iso} 15:10"), TZ, status="taken",
                  amount_taken=200, unit_taken="mg")

    records.log_symptom(con, "Headache", parse_local(f"{iso} 14:00"), TZ,
                        severity=6, category="headache", quality="dull",
                        course="improving")


def build_model(con, day: date) -> DayModel:
    iso = day.isoformat()
    # scheduled slots exist only once a day is materialised; doing it here means
    # every day the user opens shows its doses (idempotent, unique per slot).
    # Future days are left alone so a later dose change has nothing to withdraw.
    if iso <= date.today().isoformat():
        meds.materialize_day(con, iso)
    totals = ns.day_totals(con, iso)
    nutrients = {n["nutrient_code"]: n for n in totals["nutrients"]}

    rows = con.execute(
        """select d.dose_event_id, d.event_id, d.regimen_id, d.scheduled_local_time, d.status,
                  d.taken_at_utc, d.is_prn, s.name, s.strength, r.dose_amount, r.dose_unit
           from dose_event d
           join regimen r on r.regimen_id = d.regimen_id
           join substance s on s.substance_id = r.substance_id
           join health_event e on e.event_id = d.event_id
           where e.deleted_at_utc is null
             and (d.scheduled_local_date = ?
                  or (d.is_prn = 1 and e.local_date = ?))
           order by coalesce(d.scheduled_local_time,'99:99')""",
        (iso, iso)).fetchall()

    doses = []
    for r in rows:
        when = (r["scheduled_local_time"] or "")[:5]
        if r["is_prn"]:
            when = "PRN"
        doses.append(DoseRowData(
            dose_event_id=r["dose_event_id"], regimen_id=r["regimen_id"],
            time=when, name=r["name"],
            dose=(f"{r['dose_amount']:g} {r['dose_unit'] or ''}".strip()
                  if r["dose_amount"] is not None else (r["strength"] or "")),
            status=r["status"],
            taken_at=(parse_utc(r["taken_at_utc"]).astimezone(ZoneInfo(TZ))
                      .strftime("%H:%M") if r["taken_at_utc"] else None),
            is_prn=bool(r["is_prn"]),
            prn_note="as needed" if r["is_prn"] else "",
            event_id=r["event_id"]))

    meal_rows = con.execute(
        """select e.event_id, substr(e.local_time,1,5) as t, e.event_subtype,
                  (select group_concat(mi.food_name_snapshot, ', ')
                     from meal_item mi where mi.event_id = e.event_id
                      and mi.voided_at_utc is null) as items,
                  (select sum(n.amount) from v_meal_item_nutrient n
                     where n.event_id = e.event_id
                       and n.nutrient_code = 'energy_kcal') as kcal
           from health_event e
           where e.event_type='meal' and e.deleted_at_utc is null
             and e.local_date = ? and coalesce(e.event_subtype,'') <> 'water'
           order by e.local_time""", (iso,)).fetchall()
    meals = [MealRowData(time=r["t"], label=(r["event_subtype"] or "meal").title(),
                         summary=(r["items"] or "")[:46], kcal=r["kcal"],
                         event_id=r["event_id"])
             for r in meal_rows]
    # every usual meal not logged yet gets an empty slot to log it in. A meal
    # saved without a name counts for the slot its time suggests (07:15 is
    # breakfast), so it does not leave that slot looking empty.
    def slot_of(row) -> str:
        name = (row["event_subtype"] or "").lower()
        if name in ("breakfast", "lunch", "dinner", "snack"):
            return name
        if name in ("brunch",):
            return "breakfast"
        if name in ("supper",):
            return "dinner"
        try:
            h, m = (int(x) for x in (row["t"] or "")[:5].split(":"))
        except ValueError:
            return ""
        mins = h * 60 + m
        return ("breakfast" if mins < 630 else "lunch" if mins < 900
                else "dinner" if 1020 <= mins <= 1290 else "snack")

    seen = {slot_of(r) for r in meal_rows}
    if meals:
        for slot in ("breakfast", "lunch", "dinner", "snack"):
            if slot not in seen:
                meals.append(MealRowData(time="", label=slot.title(), summary="",
                                         kcal=None, logged=False))

    sym = con.execute(
        """select substr(e.local_time,1,5) as t, s.symptom_name, s.severity,
                  s.quality, s.course, e.event_id
           from symptom_event s join health_event e on e.event_id = s.event_id
           where e.local_date = ? and e.deleted_at_utc is null
           order by e.local_time""", (iso,)).fetchall()
    symptoms = [{"time": r["t"], "name": r["symptom_name"], "severity": r["severity"],
                 "note": " · ".join(x for x in (r["quality"], r["course"]) if x),
                 "event_id": r["event_id"]}
                for r in sym]

    week = con.execute(
        """select count(distinct local_date) from health_event
           where event_type='meal' and deleted_at_utc is null
             and local_date between ? and ?""",
        ((day - timedelta(days=6)).isoformat(), iso)).fetchone()[0]
    unverified = con.execute("select count(*) from v_review_queue").fetchone()[0]
    measurements = con.execute(
        """select count(*) from measurement m join health_event e
           on e.event_id = m.event_id
           where e.local_date = ? and e.deleted_at_utc is null""", (iso,)).fetchone()[0]
    item_count = con.execute(
        """select count(*) from meal_item mi join health_event e
           on e.event_id = mi.event_id
           where e.local_date = ? and mi.voided_at_utc is null
             and e.deleted_at_utc is null""", (iso,)).fetchone()[0]

    return DayModel(
        day=day.strftime("%a %d %b %Y"), weekday=day.strftime("%A"),
        meals_logged=sum(1 for m in meals if m.logged),
        planned_meals=PLANNED_MEALS, nutrients=nutrients,
        mismatches=len(totals["unit_mismatches"]),
        fluid_ml=nutrients.get("fluid_ml", {}).get("total_amount"),
        doses=doses, symptoms=symptoms, meals=meals, item_count=item_count,
        measurements=measurements, week_logged=week, unverified=unverified)


# --------------------------------------------------------------------------
SCREEN_ATTRS = ("timeline_screen", "records_screen", "review_screen", "meds_screen",
                "symptoms_screen", "activity_screen", "sleep_screen",
                "clinical_screen", "reports_screen", "repro_screen", "phone_screen",
                "dictation_screen")


def forget_screens(win) -> None:
    """The content area holds one screen at a time and deletes the one it
    replaces, so a remembered screen is a dead widget. Forget them all before
    another screen is put up; the next visit builds a fresh one."""
    for attr in SCREEN_ATTRS:
        setattr(win, attr, None)


def refresh_day(win, con, day: date, *, keep_status: bool = False) -> None:
    """Rebuild the Day screen from the database. Used after every write."""
    forget_screens(win)
    win.rail.set_active("day")
    model = build_model(con, day)
    theme = win.theme

    def dose_handler(dose_event_id: int, status: str):
        prior = undo.snapshot_dose(con, dose_event_id)
        row = con.execute(
            """select d.regimen_id, d.scheduled_local_date, d.scheduled_local_time,
                      r.tz_name
               from dose_event d join regimen r on r.regimen_id = d.regimen_id
               where d.dose_event_id=?""",
            (dose_event_id,)).fetchone()
        zone = row["tz_name"] or TZ
        today_there = datetime.now(ZoneInfo(zone)).date().isoformat()
        if row["scheduled_local_date"] >= today_there:
            # answered today: the dose was taken now, and lateness follows from that
            meds.confirm_dose(con, dose_event_id, status=status,
                              when=datetime.now(timezone.utc), tz_name=zone)
            when = datetime.now(ZoneInfo(zone)).strftime("%H:%M")
        else:
            # back-filling an earlier day: the real time is unknown, so the slot
            # time is used and the provenance row says so
            stamp = parse_local(f"{row['scheduled_local_date']} "
                                f"{row['scheduled_local_time'] or '08:00'}")
            meds.log_dose(con, row["regimen_id"], stamp, zone, status=status,
                          scheduled_date=row["scheduled_local_date"],
                          scheduled_time=row["scheduled_local_time"],
                          note="back-filled on a later day: time taken not "
                               "recorded, slot time used")
            when = stamp.strftime("%H:%M")
        win.day_view.mark_dose(dose_event_id, status, when)
        refresh_day(win, con, day)
        description = f"{when} dose"
        win.status.offer_undo(undo.dose_undo(con, dose_event_id, prior, description))

    def open_log():
        show_quick_add(win, con, day)

    actions = {
        "prev": lambda: goto_day(win, con, day - timedelta(days=1)),
        "next": lambda: goto_day(win, con, day + timedelta(days=1)),
        "today": lambda: goto_day(win, con, date.today()),
        "fluid": lambda ml: log_water(win, con, day, ml),
        "slot": lambda name: show_quick_add(win, con, day, slot=name),
        "record_dose": lambda: win.rail.destination.emit("meds"),
        "record_symptom": lambda: win.rail.destination.emit("symptoms"),
        "edit_meal": lambda event_id: open_edit(win, event_id),
        "edit_entry": lambda event_id: open_entry_edit(win, ("event", event_id)),
    }
    view = DayView(theme, model, on_dose=dose_handler, on_log=open_log,
                   actions=actions)
    delta = (day - date.today()).days
    title = {0: "Today", -1: "Yesterday", 1: "Tomorrow"}.get(delta, day.strftime("%A"))
    bar = TopBar(theme, title, day.strftime("%A %d %B %Y").replace(" 0", " "),
                 right_text="")
    bar.quick_add_requested.connect(open_log)
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(view)
    win.set_inspector(day_inspector(theme, model))
    win.day_view, win.model = view, model


def goto_day(win, con, day: date, note: str = "") -> None:
    """Move the Day screen to another date."""
    win.day = day
    win.timeline_screen = None
    refresh_day(win, con, day)
    win.rail.set_active("day")
    if not note:
        delta = (day - date.today()).days
        note = {0: "Today", -1: "Yesterday", 1: "Tomorrow"}.get(
            delta, day.strftime("%A %d %B %Y"))
    win.status.say(note)


def water_food_id(con) -> int:
    """The food the fluid buttons log. Created the first time it is needed."""
    row = con.execute(
        """select food_id from food where lower(name)='water'
           and basis_unit='mL' and deleted_at_utc is null
           order by food_id limit 1""").fetchone()
    if row is not None:
        return int(row[0])
    return ns.upsert_food(con, "Water", kind="custom", basis_unit="mL",
                          nutrients={"fluid_ml": _nut(100, "mL", "custom")},
                          servings=[{"label": "glass", "grams": 250}])


def log_water(win, con, day: date, ml: int) -> dict:
    """One click: water, this many mL, at the current clock time on this day."""
    when = parse_local(f"{day.isoformat()} {datetime.now().strftime('%H:%M')}")
    result = ns.log_meal(con, when, TZ,
                         [{"food_id": water_food_id(con), "quantity": ml,
                           "unit": "mL"}], subtype="water")
    refresh_day(win, con, day)
    win.status.offer_undo(undo.meal_undo(con, result["event_id"],
                                         f"{ml} mL water"))
    return result


def open_search(win):
    """'/' — search every record, or run one of the listed commands."""
    existing = getattr(win, "search_palette", None)
    if existing is not None:
        existing.input.setFocus()
        return existing

    today = date.today()

    def pick(target):
        win.search_palette = None
        if isinstance(target, Command):
            target.run()
            return
        if target.kind == "food":
            show_quick_add(win, win.con, win.day, prefill=target.title + " ")
            return
        goto_day(win, win.con, date.fromisoformat(target.date),
                 note=f"{target.title}  ·  {target.date}")

    commands = [
        Command("Quick add a meal", SC.key_for("quick_add"),
                lambda: show_quick_add(win, win.con, win.day)),
        Command("Day · today", today.strftime("%a %d %b %Y"),
                lambda: goto_day(win, win.con, today, note="Day · today")),
        Command("Day · yesterday", (today - timedelta(days=1)).strftime("%a %d %b %Y"),
                lambda: goto_day(win, win.con, today - timedelta(days=1),
                                 note="Day · yesterday")),
        Command("Back up now", "verified snapshot, old ones pruned",
                lambda: do_backup(win, manual=True)),
        Command("Copy off-machine now", "encrypted, verified from the destination",
                lambda: do_offsite(win)),
        Command("Off-machine destination…", "choose a folder",
                lambda: do_offsite(win, choose=True)),
        Command("Edit last meal", "correct a saved entry",
                lambda: _edit_last_meal(win)),
        Command("Open timeline", "every record, newest first",
                lambda: open_timeline(win)),
        Command("Find patterns in my data",
                "food → symptom, corrected for many tests",
                lambda: open_patterns(win)),
        Command("Import dictated notes", "a spoken day, read into entries you check",
                lambda: open_dictation(win)),
        Command("People · switch, add or delete", "each person's records kept apart",
                lambda: open_people(win)),
        Command("Lock now", SC.key_for("lock"), lambda: win.lock.lock()),
    ]
    palette = SearchPalette(win.theme, win, win.con, commands, on_pick=pick)
    palette.dismissed.connect(lambda: setattr(win, "search_palette", None))
    palette.show()
    palette.raise_()
    win.search_palette = palette
    return palette


def open_people(win, dialog=None):
    """Who else uses this PC: open their records, add, rename or delete people.
    Opening someone else closes this window the usual way (with its backup)
    and the app reopens on their records."""
    from .people import PeopleDialog
    person = getattr(win, "person", None)
    dlg = dialog or PeopleDialog(win.theme, open_now=person.id if person else "", parent=win)
    if dialog is None:
        dlg.exec()
    if person is not None:
        from ..services import people as PP
        fresh = PP.get(person.id)               # renamed in the dialog?
        if fresh is not None and fresh.name != person.name:
            win.person = fresh
            win.setWindowTitle(f"Personal Health · {fresh.name}")
    chosen = dlg.chosen
    if chosen is not None and (person is None or chosen.id != person.id):
        win.switch_to = chosen
        win.status.say(f"Opening {chosen.name}'s records…")
        win.close()
    return dlg


def open_help(win):
    existing = getattr(win, "help_sheet", None)
    if existing is not None:
        existing.raise_()
        return existing
    sheet = HelpSheet(win.theme, win)
    sheet.dismissed.connect(lambda: setattr(win, "help_sheet", None))
    sheet.show()
    sheet.raise_()
    win.help_sheet = sheet
    return sheet


def do_backup(win, manual: bool = False) -> dict:
    """Write a verified snapshot. Manual runs ignore the once-a-day policy."""
    result = backup_on_quit(win.con, min_hours=0.0 if manual else 20.0)
    win.last_backup = result
    win.rail.refresh_backup()
    win.status.say(result["message"])
    return result


def _offsite_destination(win, choose: bool = False):
    """Pick or reuse the destination. Never invents one."""
    from ..services.vault import load_config, save_config
    cfg = load_config()
    path = cfg.get("offsite_path")
    if path and not choose:
        return path
    picked = QFileDialog.getExistingDirectory(
        win, "Destination for encrypted copies", path or str(Path.home()))
    if not picked:
        return None
    save_config({**cfg, "offsite_path": picked})
    from ..services.vault import destination_report
    report = destination_report(picked)
    win.rail.refresh_offsite()
    win.status.say(f"Destination set · {report['note']}")
    return picked


def do_offsite(win, choose: bool = False) -> dict:
    """Seal a fresh snapshot, write it to the destination, verify it there."""
    from ..services import vault
    dest = _offsite_destination(win, choose=choose)
    if dest is None:
        win.status.say("Off-machine copy cancelled · nothing was written")
        return {"written": False, "reason": "cancelled"}
    try:
        result = vault.copy_offsite(win.con, dest)
    except Exception as exc:      # a failed copy is reported, never silent
        win.status.say(f"Off-machine copy failed: {exc}")
        return {"written": False, "reason": "failed", "error": repr(exc)}
    win.last_offsite = result
    win.rail.refresh_offsite()
    win.status.say_unless_undo(vault.status_line(result))
    return result


def _after_edit(win):
    """Reload whichever screen is showing, so the correction is visible at once."""
    for attr in SCREEN_ATTRS:
        screen = getattr(win, attr, None)
        if screen is None or not hasattr(screen, "reload"):
            continue
        try:
            screen.reload()
        except RuntimeError:          # a screen already replaced: rebuild Day
            break
        if attr == "timeline_screen":
            first = screen.model.next_event_row(-1)
            win.set_inspector(Inspector(win.theme))
            if first is not None:
                screen._current(screen.model.index(first), None)
        elif attr == "meds_screen":
            from .meds import meds_inspector
            win.set_inspector(meds_inspector(win.theme, win.con, screen.day))
        elif attr == "repro_screen":
            from .repro import repro_inspector
            win.set_inspector(repro_inspector(win.theme, win.con))
        elif hasattr(screen, "select_first"):
            win.set_inspector(Inspector(win.theme))
            screen.select_first()
        else:
            win.set_inspector(Inspector(win.theme))
        return
    refresh_day(win, win.con, win.day)


def open_entry_edit(win, ref):
    """Edit or delete any entry. A meal opens the meal editor instead."""
    from ..services import entries as EN
    from .entry_edit import EditEntryPanel
    from .quickadd import Overlay
    if EN.kind_of(win.con, ref) == "meal":
        return open_edit(win, ref[1])
    existing = getattr(win, "edit_overlay", None)
    if existing is not None:
        existing.deleteLater()
        win.edit_overlay = None

    def save(r, raw):
        result = EN.save(win.con, r, raw)
        _after_edit(win)
        n = len(result["changed"])
        win.status.say(f"Saved · {n} field(s) changed · old values kept in the audit log")
        return result

    def delete(r):
        result = EN.delete(win.con, r)
        _after_edit(win)
        win.status.say(result["message"])
        return result

    overlay = Overlay(win.theme, win)
    panel = EditEntryPanel(win.theme, win.con, ref, save, delete)
    overlay.panel.setLayout(QVBoxLayout())
    overlay.panel.layout().setContentsMargins(0, 0, 0, 0)
    overlay.panel.layout().addWidget(panel)
    overlay.show()
    overlay.raise_()

    def done(_r=None):
        if win.edit_overlay is overlay:
            win.edit_overlay = None
        overlay.dismiss()

    panel.saved.connect(done)
    panel.dismissed.connect(done)
    overlay.closed.connect(done)
    win.edit_overlay = overlay
    win.edit_panel = panel
    return overlay, panel


def add_edit_button(win, insp, ref, text="Edit or delete"):
    """Put an Edit button at the bottom of an inspector for the selected entry."""
    from PySide6.QtWidgets import QPushButton
    btn = QPushButton(text)
    btn.setObjectName("ghost")
    btn.setCursor(Qt.PointingHandCursor)
    btn.setToolTip("Change this entry or delete it. Old values stay in the audit log.")
    btn.clicked.connect(lambda _f=False: open_entry_edit(win, ref))
    n = insp.col.count()
    last = insp.col.itemAt(n - 1) if n else None
    if last is not None and last.spacerItem() is not None:
        insp.col.insertWidget(n - 1, btn)
    else:
        insp.col.addWidget(btn)
    insp.edit_btn = btn
    return btn


def event_ref(con, table: str, rid: int):
    """Screen ids (symptom_event_id, activity_id…) -> the entry's Ref."""
    key = {"symptom_event": "symptom_event_id", "activity_session": "activity_id",
           "sleep_record": "sleep_id", "procedure": "procedure_id",
           "measurement": "measurement_id"}[table]
    row = con.execute(f"select event_id from {table} where {key}=?", (rid,)).fetchone()
    return ("event", row[0]) if row else None


def _apply_edit(win, event_id: int, payload: dict) -> dict:
    from ..services import corrections
    if payload.get("delete"):
        corrections.delete_event(win.con, event_id)
        _after_edit(win)
        win.status.say("Entry removed · it stays in the audit log")
        return {"deleted": event_id}

    from ..db.connection import tx
    count = 0
    # one transaction for the whole sheet: if any line is refused, nothing is
    # saved, which is what the sheet then tells the user
    with tx(win.con):
        for item_id, qty, unit in payload.get("changed", []):
            corrections.replace_item(win.con, item_id, quantity=qty, unit=unit)
            count += 1
        for item_id in payload.get("removed", []):
            corrections.void_item(win.con, item_id)
            count += 1
        meta = payload.get("meta") or {}
        moved = corrections.update_event(
            win.con, event_id, local_date=meta.get("local_date"),
            local_time=meta.get("local_time"), subtype=meta.get("subtype"))
    _after_edit(win)
    win.status.say(f"Corrected · {count} item change(s)"
                   + (f" · {len(moved['changed'])} field(s) moved"
                      if moved["changed"] else "")
                   + " · old values kept in provenance")
    return {"changed": count, "moved": moved["changed"]}


def open_edit(win, event_id: int):
    """Correct a saved meal. Every change is a void-and-replace, never an edit."""
    from .quickadd import Overlay
    existing = getattr(win, "edit_overlay", None)
    if existing is not None:
        win.edit_overlay.deleteLater()
        win.edit_overlay = None
    overlay = Overlay(win.theme, win)
    panel = EditMealPanel(win.theme, win.con, event_id,
                          lambda eid, p: _apply_edit(win, eid, p))
    overlay.panel.setLayout(QVBoxLayout())
    overlay.panel.layout().setContentsMargins(0, 0, 0, 0)
    overlay.panel.layout().addWidget(panel)
    overlay.show()
    overlay.raise_()

    def done(_r=None):
        if win.edit_overlay is overlay:
            win.edit_overlay = None
        overlay.dismiss()

    panel.saved.connect(done)
    panel.dismissed.connect(done)
    overlay.closed.connect(done)
    win.edit_overlay = overlay
    win.edit_panel = panel
    return overlay, panel


def timeline_inspector(theme, con, event_id, on_edit=None):
    """Selection detail: the fields, and where each one came from."""
    from ..services.timeline import event_detail
    insp = Inspector(theme)
    d = event_detail(con, event_id)
    if not d:
        return insp
    from .shell import label
    insp.section("selected")
    insp.add_text(f"{d['type'].title()} · {d['date']} {d['time']}", "meta")
    insp.col.setSpacing(4)
    if d["items"]:
        insp.section("items")
        for it in d["items"]:
            qty = f"{it['quantity']:g} {it['unit']}"
            insp.add_text(f"{it['food_name_snapshot']} · {qty}")
    insp.section("where it came from")
    insp.add_text({"user_entered": "Entered by you",
                   "calculated": "Worked out by the app",
                   "file_import": "Imported from a file",
                   "ocr": "Read from a document"}.get(
                       d["source_type"], str(d["source_type"]).replace("_", " ")),
                  "tiny")
    if d["verification"] and d["verification"] != "confirmed":
        insp.add_text(f"Status: {d['verification']}", "tiny")
    if d["provenance"]:
        insp.section("change history")
        for row in d["provenance"][:8]:
            what = {"origin": "first saved", "correction": "corrected",
                    "deletion": "removed", "verification": "confirmed",
                    "rejection": "rejected"}.get(row["change_type"],
                                                  row["change_type"])
            insp.add_text(f"{what.capitalize()}"
                          + (f" · {row['source_ref']}" if row["source_ref"] else ""),
                          "tiny", wrap=True)
    if on_edit is not None and d["type"] == "meal":
        from PySide6.QtWidgets import QPushButton
        btn = QPushButton("Edit this meal")
        btn.setObjectName("ghost")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("Correct quantities or time — logged as a correction")
        btn.clicked.connect(lambda: on_edit(event_id))
        insp.col.addWidget(btn)
    insp.section("time zone")
    insp.add_text(f"{d['tz_name'] or 'local'}", "tiny")
    insp.col.addStretch(1)
    return insp


def open_timeline(win):
    """Screen 1: every event, virtualised, newest first."""
    from .timeline import TimelineScreen
    if getattr(win, "timeline_screen", None) is not None:
        win.rail.set_active("timeline")
        return win.timeline_screen
    from ..services import timeline as TL

    def on_select(event_id: int):
        insp = timeline_inspector(win.theme, win.con, event_id)
        kind = win.con.execute("select event_type from health_event where event_id=?",
                               (event_id,)).fetchone()
        if kind is not None:
            add_edit_button(win, insp, ("event", event_id),
                            "Edit this meal" if kind[0] == "meal" else "Edit or delete")
        win.set_inspector(insp)

    # the empty inspector must exist *before* the screen selects its first row,
    # otherwise the selection lands and is immediately overwritten
    win.set_inspector(Inspector(win.theme))
    screen = TimelineScreen(win.theme, win.con, on_select)
    bar = TopBar(win.theme, "Timeline", "everything you have recorded, newest first",
                 right_text=f"{TL.count(win.con):,} events on file")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("timeline")
    win.timeline_screen = screen
    # populate the inspector once every widget is wired, so the first row's
    # detail is deterministic rather than dependent on construction order
    first = screen.model.next_event_row(-1)
    if first is not None:
        screen._current(screen.model.index(first), None)
    win.status.say(f"{TL.count(win.con):,} entries in your timeline")
    return screen


def open_patterns(win):
    """Run the scan, render both charts, show the screen."""
    from ..analytics import candidates as C
    from ..analytics import exposure
    from ..reporting import charts
    start = (win.day - timedelta(days=55)).isoformat()
    end = win.day.isoformat()
    cands = C.candidates(win.con, start, end)
    if not cands.foods or not cands.symptoms:
        from .correlate import PatternsEmpty
        forget_screens(win)
        win.timeline_screen = None
        view = PatternsEmpty(win.theme, cands, start, end)
        bar = TopBar(win.theme, "Patterns", "which foods go with which symptoms")
        bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
        bar.search_requested.connect(lambda: open_search(win))
        win.set_topbar(bar)
        win.set_inspector(Inspector(win.theme))
        win.set_content(view)
        win.rail.set_active("patterns")
        win.status.say("Patterns needs more days with both meals and symptoms "
                       "logged before it can compare anything")
        win.pattern_view = view
        return view
    results = exposure.scan(win.con, cands.foods, cands.symptoms, start, end)
    logged = results[0].logged_days if results else 0
    total = results[0].total_days if results else 0
    meta = {"logged_days": logged, "total_days": total,
            "coverage_pct": (100.0 * logged / total) if total else 0.0,
            "pairs": len(results)}

    tmp = Path(tempfile.gettempdir()) / "personal-health-charts"
    cover = charts.forest_plot(
        results, tmp / "pairs.png",
        title=f"food → symptom, {start} to {end}, lag 6 h")
    best = results[0]
    ribbon = charts.day_ribbon(
        win.con, best.food, best.symptom, start, end, 6.0, tmp / "days.png",
        title=f"{best.food} → {best.symptom}, every day")
    view = PatternView(win.theme, results, cover, ribbon, cands, meta,
                       on_save=lambda: save_patterns(win))
    win.pattern_export = {"results": results, "cover_path": cover["path"],
                          "ribbon_path": ribbon["path"], "meta": meta,
                          "start": start, "end": end,
                          "n_foods": len(cands.foods), "n_symptoms": len(cands.symptoms)}
    bar = TopBar(win.theme, "Patterns", f"{start} → {end}",
                 right_text=f"{meta['pairs']} pairs · {meta['coverage_pct']:.0f}% coverage")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(view)
    win.rail.set_active("patterns")
    win.status.say(f"Tested {meta['pairs']} food → symptom pairs across "
                   f"{meta['logged_days']} logged days")
    win.pattern_view = view
    return view


def save_patterns(win, path=None) -> Path | None:
    """Save the Patterns results: a PDF to print, or a PNG of both charts.
    The file type follows the name the person picks."""
    from ..reporting import patterns_export as PE
    data = getattr(win, "pattern_export", None)
    if not data:
        return None
    if path is None:
        default = Path.home() / "Documents" / f"patterns-{data['end']}.pdf"
        if not default.parent.exists():
            default = Path.home() / default.name
        path, _f = QFileDialog.getSaveFileName(
            win, "Save patterns", str(default),
            "PDF, to print or share (*.pdf);;Picture of the charts (*.png)")
        if not path:
            return None
    path = Path(path)
    try:
        if path.suffix.lower() == ".png":
            PE.save_png(path, cover_path=data["cover_path"],
                        ribbon_path=data["ribbon_path"])
        else:
            if path.suffix.lower() != ".pdf":
                path = path.with_suffix(".pdf")
            PE.save_pdf(path, **data)
    except OSError as exc:
        win.status.say(f"Could not save {path.name}: {exc}")
        return None
    win.status.say(f"Saved {path.name} in {path.parent}"
                   + (" · open it and press Ctrl+P to print" if path.suffix == ".pdf" else ""))
    return path


def _edit_last_meal(win):
    row = win.con.execute(
        """select event_id from health_event where event_type='meal'
             and deleted_at_utc is null order by occurred_at_utc desc limit 1"""
    ).fetchone()
    if row is None:
        win.status.say("No meal recorded yet — nothing to edit")
        return None
    return open_edit(win, row[0])


def _quit_backup(win, directory=None) -> dict:
    result = backup_on_quit(win.con, directory)
    win.last_backup = result
    win.rail.refresh_backup()
    return result


def make_window(theme_name: str, db_path, day: date = DEMO_DAY,
                lock_minutes: int = 15, backup_directory=None,
                backup_on_close: bool = True, backup_timer: bool = True,
                backup_tick_ms: int = 60_000, backup_min_minutes: float = 30,
                person=None):
    guard.install()          # the window cannot be built into a networked process
    con = open_db(db_path)
    theme = th.LIGHT if theme_name == "light" else th.DARK
    win = MainWindow(theme)
    win.person = person              # whose records these are (None: a file given)
    win.switch_to = None             # set by People: whose records to open next
    if person is not None:
        win.setWindowTitle(f"Personal Health · {person.name}")
    win.con = con
    win.day = day
    win.search_palette = None
    win.help_sheet = None
    win.overlay = None
    win.edit_overlay = None
    win.records_screen = None
    win.review_screen = None
    win.meds_screen = None
    win.symptoms_screen = None
    win.activity_screen = None
    win.sleep_screen = None
    win.clinical_screen = None
    win.reports_screen = None
    win.repro_screen = None
    win.phone_screen = None
    win.dictation_screen = None
    win.last_backup = None
    win.rail.backup_dir = backup_directory

    refresh_day(win, con, day)
    win.status.on_undo = lambda: refresh_day(win, con, win.day)

    model = win.model
    win.status.say(
        "Nothing recorded for this date yet · press "
        f"{SC.key_for('quick_add')} to add a meal"
        if not model.meals_logged else
        f"{model.meals_logged} meals on file for this date")

    win.lock = IdleLock(win, theme, minutes=lock_minutes)

    def open_quick():
        present = getattr(win, "overlay", None)
        if present is not None:
            win.quick_panel.input.setFocus()
            return present
        return show_quick_add(win, win.con, win.day)

    def rail_clicked(key: str):
        if key not in ("quick", "patterns", "people"):   # dialogs keep the screen
            forget_screens(win)
        if key == "quick":
            open_quick()
        elif key == "timeline":
            open_timeline(win)
        elif key == "day":
            win.timeline_screen = None
            win.rail.set_active("day")
            refresh_day(win, con, win.day)
        elif key == "records":
            win.timeline_screen = None
            open_records(win)
        elif key == "review":
            win.timeline_screen = None
            open_review(win)
        elif key == "meds":
            win.timeline_screen = None
            open_meds(win)
        elif key == "symptoms":
            win.timeline_screen = None
            open_symptoms(win)
        elif key == "activity":
            win.timeline_screen = None
            open_activity(win)
        elif key == "sleep":
            win.timeline_screen = None
            open_sleep(win)
        elif key == "clinical":
            win.timeline_screen = None
            open_clinical(win)
        elif key == "repro":
            win.timeline_screen = None
            open_repro(win)
        elif key == "reports":
            win.timeline_screen = None
            open_reports(win)
        elif key == "patterns":
            if open_patterns(win) is not None:
                forget_screens(win)
        elif key == "phone":
            win.timeline_screen = None
            open_phone(win)
        elif key == "dictation":
            win.timeline_screen = None
            open_dictation(win)
        elif key == "people":
            open_people(win)

    win.on_search = lambda: open_search(win)
    win.on_help = lambda: open_help(win)
    win.rail.set_review_count(records.review_count(con))
    # phone files arriving in the inbox folder (Drive, OneDrive, Downloads)
    from PySide6.QtCore import QTimer
    check_phone_inbox(win)
    win.inbox_timer = QTimer(win)
    win.inbox_timer.setInterval(120_000)
    win.inbox_timer.timeout.connect(lambda: check_phone_inbox(win))
    win.inbox_timer.start()
    win.rail.destination.connect(rail_clicked)
    win.shortcuts = SC.install(win, {
        "quick_add": open_quick,
        "lock": win.lock.lock,
        "backup": lambda: do_backup(win, manual=True),
    })
    # in-session checkpoints: the backup that does not need a clean quit
    win.backup_timer = None
    if backup_timer:
        timer = BackupTimer(con, backup_directory, tick_ms=backup_tick_ms,
                            min_minutes=backup_min_minutes, parent=win)

        def on_written(result: dict):
            win.last_backup = result
            win.rail.refresh_backup()
            win.status.say_unless_undo(status_line(result))

        def on_failed(result: dict):
            # a failing timer is surfaced once, not shouted every minute
            win.status.say_unless_undo(f"Automatic backup failed: "
                                       f"{result.get('error', 'unknown')}")
            timer.stop()

        timer.written.connect(on_written)
        timer.failed.connect(on_failed)
        timer.start()
        win.backup_timer = timer

    def shutdown():
        if win.backup_timer is not None:
            win.backup_timer.stop()          # no timer during teardown
        _quit_backup(win, backup_directory)

    if backup_on_close:
        win.on_close = shutdown
    return win


def show_quick_add(win, con, day: date, prefill: str = "", slot: str = ""):
    from ..services import foodpack as FP
    index = FP.FastFoodIndex.load(con)
    overlay = Overlay(win.theme, win)
    panel = QuickAddPanel(win.theme, index,
                          lambda payload: _save(win, con, day, payload),
                          con=con, day=day)
    overlay.panel.setLayout(QVBoxLayout())
    overlay.panel.layout().setContentsMargins(0, 0, 0, 0)
    overlay.panel.layout().addWidget(panel)
    overlay.show()
    overlay.raise_()
    if slot:
        panel.set_slot(slot)
    if prefill:
        panel.input.setText(prefill)       # parses immediately, still unsaved
    panel.input.setFocus()

    def done(_result=None):
        if win.quick_panel is panel:
            win.quick_panel = None
        if win.overlay is overlay:
            win.overlay = None
        overlay.dismiss()

    panel.saved.connect(done)
    panel.dismissed.connect(done)
    overlay.closed.connect(done)
    win.quick_panel, win.overlay = panel, overlay
    return overlay, panel


def _save(win, con, day: date, payload: dict) -> dict:
    hint = payload["time_hint"]
    clock = (f"{hint[0]:02d}:{hint[1]:02d}" if hint
             else datetime.now().strftime("%H:%M"))
    when = parse_local(f"{day.isoformat()} {clock}")
    result = ns.log_meal(con, when, TZ, payload["items"],
                         subtype=payload["subtype"], notes=payload["raw"])
    description = (f"{payload['subtype'] or 'meal'} at {when.strftime('%H:%M')}")
    refresh_day(win, con, day)
    win.day = day
    win.status.offer_undo(undo.meal_undo(con, result["event_id"], description))
    return {"event_id": result["event_id"], "when": when.strftime("%H:%M")}


def shot(win, path: str, scale: int = 2) -> str:
    app = QApplication.instance() or QApplication([])
    win.resize(th.DEF_W, th.DEF_H)
    win.show()
    for _ in range(4):
        app.processEvents()
    img = QImage(win.width() * scale, win.height() * scale, QImage.Format_ARGB32)
    img.fill(QColor(win.theme.bg))
    p = QPainter(img)
    p.scale(scale, scale)
    win.render(p, QPoint(0, 0))
    p.end()
    img.save(path)
    return path


# ---------------------------------------------------------------------------
# S5 · Records and Review
# ---------------------------------------------------------------------------
def open_records(win):
    from .records import RecordsScreen, doc_inspector, lab_inspector
    if getattr(win, "records_screen", None) is not None:
        win.rail.set_active("records")
        return win.records_screen

    def on_select(kind: str, rid: int):
        if kind == "docs":
            insp = doc_inspector(win.theme, win.con, rid)
            add_edit_button(win, insp, ("document", rid))
        else:
            insp = lab_inspector(win.theme, win.con, rid)
            ref = event_ref(win.con, "measurement", rid)
            if ref:
                add_edit_button(win, insp, ref)
        win.set_inspector(insp)

    win.set_inspector(Inspector(win.theme))
    screen = RecordsScreen(win.theme, win.con, on_select,
                           on_import=lambda: open_import(win), tz_name=TZ)
    bar = TopBar(win.theme, "Readings & documents", "weight, blood pressure, lab results and files",
                 right_text="originals kept in the local store")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("records")
    win.records_screen = screen
    screen.select_first()
    win.status.say(screen.summary_text())
    return screen


def open_review(win):
    from .review import ReviewScreen, review_inspector
    if getattr(win, "review_screen", None) is not None:
        win.review_screen.reload()
        win.rail.set_review_count(records.review_count(win.con))
        win.set_inspector(review_inspector(win.theme, win.con))
        win.rail.set_active("review")
        return win.review_screen

    win.set_inspector(review_inspector(win.theme, win.con))
    # entering the screen re-reads the queue: items may have arrived since the
    # rail was built, and a stale badge is a false claim about what is pending
    win.rail.set_review_count(records.review_count(win.con))
    screen = ReviewScreen(win.theme, win.con)

    def after(status: str, item):
        # the badge is a count of pending decisions; it has to move with them
        win.rail.set_review_count(records.review_count(win.con))
        win.set_inspector(review_inspector(win.theme, win.con))
        left = records.review_count(win.con)
        win.status.say(
            f"{item['label']} {'accepted' if status == 'confirmed' else 'rejected'}"
            f" · {left} item(s) still waiting"
            if left else
            f"{item['label']} {'accepted' if status == 'confirmed' else 'rejected'}"
            " · queue is clear")

    screen.resolved.connect(lambda: None)
    screen.on_change = after
    win.set_topbar(TopBar(win.theme, "To review",
                          "values waiting for your yes or no",
                          right_text="nothing counts until you accept it"))
    win.set_content(screen)
    win.rail.set_active("review")
    win.review_screen = screen
    win.status.say(f"{records.review_count(win.con)} item(s) awaiting confirmation")
    return screen


def _guess_kind(path: Path) -> str:
    name = path.name.lower()
    if any(k in name for k in ("lab", "cmp", "cbc", "panel", "lipid", "a1c")):
        return "lab"
    if any(k in name for k in ("ct", "mri", "xray", "x-ray", "ultrasound", "imaging")):
        return "imaging"
    if any(k in name for k in ("pathology", "biopsy")):
        return "pathology"
    if "discharge" in name:
        return "discharge"
    if any(k in name for k in ("med", "prescription")):
        return "med_list"
    return "report"


def open_import(win):
    """Import an original file. Copied in, never uploaded, never rewritten."""
    path, _filter = QFileDialog.getOpenFileName(
        win, "Import a document", str(Path.home()),
        "Documents (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.txt)")
    if not path:
        return None
    src = Path(path)
    res = records.import_document(win.con, src, records.documents_dir(win.con),
                                 kind=_guess_kind(src), title=src.stem)
    screen = getattr(win, "records_screen", None)
    if screen is not None:
        screen.reload()
        screen.select_first()
    win.status.say("Already on file — the same file is stored once"
                   if not res["created"] else
                   f"Imported {src.name} · original copied into the local store")
    return res


# ---------------------------------------------------------------------------
# Phase 3 · Medications and Symptoms
# ---------------------------------------------------------------------------
def check_phone_inbox(win, announce: bool = True) -> int:
    """Count new phone files in the inbox folder; badge Phone in the rail and,
    the first time a file is seen, say so in the status line. Reading a local
    folder only: the app never goes online for this."""
    from ..services import inbox as IN
    try:
        found = IN.scan()
    except Exception:                    # a broken folder must not break the window
        found = []
    n = len(found)
    btn = win.rail.buttons.get("phone")
    if btn is not None:
        btn.set_badge(n)
        if n:
            btn.setToolTip(f"{n} new file(s) from your phone in the inbox folder")
    newest = found[0].sha if found else None
    if announce and newest and newest != getattr(win, "_inbox_announced", None):
        win._inbox_announced = newest
        win.status.say_unless_undo("A new file from your phone is in the inbox folder · "
                                   "open Phone to review it")
    return n


def open_phone(win):
    """Phone · import entries from the iPhone app, and make its set-up file."""
    from .phone import PhoneScreen, phone_inspector

    def imported():
        win.rail.set_review_count(records.review_count(win.con))
        win.set_inspector(phone_inspector(win.theme, win.con))
        check_phone_inbox(win, announce=False)

    win.set_inspector(phone_inspector(win.theme, win.con))
    screen = PhoneScreen(win.theme, win.con, TZ, say=win.status.say,
                         after_import=imported)
    bar = TopBar(win.theme, "Phone", "entries from your iPhone",
                 right_text="moves by file only, never over the network")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("phone")
    win.phone_screen = screen
    win.status.say("Choose a file from the phone to see what it holds")
    return screen


def open_dictation(win):
    """Dictated notes · a transcript of a spoken day, read into entries after a
    preview. Nothing is saved until the person ticks entries and presses Import."""
    from .dictation import DictationScreen, dictation_inspector

    def imported():
        win.rail.set_review_count(records.review_count(win.con))
        win.set_inspector(dictation_inspector(win.theme, win.con))

    win.set_inspector(dictation_inspector(win.theme, win.con))
    screen = DictationScreen(win.theme, win.con, TZ, say=win.status.say,
                             after_import=imported, today=win.day)
    bar = TopBar(win.theme, "Dictated notes", "a spoken day, read into entries",
                 right_text="read on this computer · you check every entry")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("dictation")
    win.dictation_screen = screen
    win.status.say("Choose a transcript file or paste the text to see what it holds")
    return screen


def open_meds(win):
    from .meds import MedsScreen, meds_inspector
    day = win.day.isoformat()
    if getattr(win, "meds_screen", None) is not None:
        win.meds_screen.day = day
        win.meds_screen.reload()
        win.set_inspector(meds_inspector(win.theme, win.con, day))
        win.rail.set_active("meds")
        return win.meds_screen

    win.set_inspector(meds_inspector(win.theme, win.con, day))
    screen = MedsScreen(win.theme, win.con, day, TZ,
                        on_edit=lambda ref: open_entry_edit(win, ref))
    bar = TopBar(win.theme, "Medications", "today's doses and what you take",
                 right_text=f"{len(meds.regimen_history(win.con))} regimen versions")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("meds")
    win.meds_screen = screen
    win.status.say(screen.summary())
    return screen


def open_symptoms(win):
    from .symptoms import SymptomsScreen, symptom_inspector
    if getattr(win, "symptoms_screen", None) is not None:
        win.symptoms_screen.day = win.day
        win.symptoms_screen.reload()
        win.rail.set_active("symptoms")
        return win.symptoms_screen

    win.set_inspector(Inspector(win.theme))
    screen = SymptomsScreen(win.theme, win.con, win.day, TZ)
    def on_symptom(rid):
        insp = symptom_inspector(win.theme, win.con, rid)
        ref = event_ref(win.con, "symptom_event", rid)
        if ref:
            add_edit_button(win, insp, ref)
        win.set_inspector(insp)
    screen.on_select = on_symptom
    bar = TopBar(win.theme, "Symptoms", "how you felt, in your own words",
                 right_text="not diagnoses")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("symptoms")
    win.symptoms_screen = screen

    def on_change():
        win.status.say(screen.summary())
    screen.changed.connect(on_change)
    win.status.say(screen.summary())
    screen.select_first()
    return screen


def open_repro(win):
    from .repro import ReproScreen, repro_inspector
    screen = ReproScreen(win.theme, win.con, min(win.day, date.today()), TZ)
    bar = TopBar(win.theme, "Reproductive health", "periods, flow, symptoms and notes")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_inspector(repro_inspector(win.theme, win.con))
    win.set_content(screen)
    win.rail.set_active("repro")
    win.repro_screen = screen

    def changed():
        win.set_inspector(repro_inspector(win.theme, win.con))
        win.status.say(screen.summary())
    screen.changed.connect(changed)
    win.status.say(screen.summary())
    return screen


# ---------------------------------------------------------------------------
# Phase 5 · Activity, Sleep, Clinical history
# ---------------------------------------------------------------------------
def open_activity(win):
    from .activity import ActivityScreen, activity_inspector
    if getattr(win, "activity_screen", None) is not None:
        win.activity_screen.day = win.day
        win.activity_screen.reload()
        win.rail.set_active("activity")
        return win.activity_screen
    win.set_inspector(Inspector(win.theme))
    screen = ActivityScreen(win.theme, win.con, win.day, TZ)
    def on_activity(rid):
        insp = activity_inspector(win.theme, win.con, rid)
        ref = event_ref(win.con, "activity_session", rid)
        if ref:
            add_edit_button(win, insp, ref)
        win.set_inspector(insp)
    screen.on_select = on_activity
    bar = TopBar(win.theme, "Activity", "walks, workouts and anything active",
                 right_text="energy only where a source said so")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("activity")
    win.activity_screen = screen
    screen.changed.connect(lambda: win.status.say(screen.summary()))
    screen.select_first()
    win.status.say(screen.summary())
    return screen


def open_sleep(win):
    from .activity import SleepScreen, sleep_inspector
    if getattr(win, "sleep_screen", None) is not None:
        win.sleep_screen.day = win.day
        win.sleep_screen.reload()
        win.rail.set_active("sleep")
        return win.sleep_screen
    win.set_inspector(Inspector(win.theme))
    screen = SleepScreen(win.theme, win.con, win.day, TZ)
    def on_sleep(rid):
        insp = sleep_inspector(win.theme, win.con, rid)
        ref = event_ref(win.con, "sleep_record", rid)
        if ref:
            add_edit_button(win, insp, ref)
        win.set_inspector(insp)
    screen.on_select = on_sleep
    bar = TopBar(win.theme, "Sleep", "one night at a time",
                 right_text="asleep and in-bed are different numbers")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("sleep")
    win.sleep_screen = screen
    screen.changed.connect(lambda: win.status.say(screen.summary()))
    screen.select_first()
    win.status.say(screen.summary())
    return screen


def open_clinical(win):
    from .clinical import ClinicalScreen, clinical_inspector
    if getattr(win, "clinical_screen", None) is not None:
        win.clinical_screen.reload()
        win.rail.set_active("clinical")
        return win.clinical_screen
    win.set_inspector(Inspector(win.theme))
    screen = ClinicalScreen(win.theme, win.con, win.day, TZ)
    def on_clinical(kind, rid):
        insp = clinical_inspector(win.theme, win.con, kind, rid)
        ref = (("condition", rid) if kind == "conditions"
               else event_ref(win.con, "procedure", rid))
        if ref:
            add_edit_button(win, insp, ref)
        win.set_inspector(insp)
    screen.on_select = on_clinical
    bar = TopBar(win.theme, "Health history", "conditions, operations and tests",
                 right_text="nothing here is inferred")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("clinical")
    win.clinical_screen = screen
    screen.changed.connect(lambda: win.status.say(screen.summary()))
    screen.select_first()
    win.status.say(screen.summary())
    return screen


def open_reports(win):
    from .reports import ReportsScreen, reports_inspector
    if getattr(win, "reports_screen", None) is not None:
        win.rail.set_active("reports")
        win.set_inspector(reports_inspector(win.theme, win.con, win.reports_screen))
        return win.reports_screen
    screen = ReportsScreen(win.theme, win.con, win.day)
    win.set_inspector(reports_inspector(win.theme, win.con, screen))
    bar = TopBar(win.theme, "Reports", "see it here, save it as a PDF or print it",
                 right_text="nothing leaves this machine")
    bar.quick_add_requested.connect(lambda: show_quick_add(win, win.con, win.day))
    bar.search_requested.connect(lambda: open_search(win))
    win.set_topbar(bar)
    win.set_content(screen)
    win.rail.set_active("reports")
    win.reports_screen = screen

    def exported(path, from_button: bool):
        # the report is already on screen, so saving just says where it went
        win.status.say(f"Report saved as {path.name} in {path.parent}")

    screen.on_exported = exported
    for box in screen.boxes.values():
        box.toggled.connect(
            lambda _on: win.set_inspector(reports_inspector(win.theme, win.con, screen)))
    win.status.say(f"{len(screen.section_titles())} section(s) selected · "
                   f"{screen.period()[0]} to {screen.period()[1]}")
    return screen
