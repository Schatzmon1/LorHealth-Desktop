"""Edit or delete any saved entry: one place that knows every kind.

Meals keep their own editor (ui/edit.py), because a meal correction voids and
replaces food items. Everything else is corrected in place here, and every
changed field leaves a provenance row with its old and new value, so the
history of an entry is never lost. A delete is a soft delete: the entry
disappears from every screen and total, and stays in the audit log.

An entry is named by a Ref: ("event", event_id) for anything on the timeline,
("condition", condition_id) because a condition can have no date and so no
event, ("document", document_id) and ("medication", substance_id).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..db.connection import tx
from ..domain.timeutil import parse_local, resolve

SEVERITY_HINT = "0 to 10"
COURSES = ["improving", "worsening", "intermittent", "unchanged", "resolved", "unknown"]
INTENSITIES = ["light", "moderate", "vigorous", "unknown"]
CONDITION_STATUS = ["active", "in_remission", "resolved", "historical", "suspected"]
PROCEDURE_KINDS = ["surgery", "endoscopy", "imaging", "biopsy", "test", "therapy", "other"]
DOC_KINDS = ["report", "lab", "imaging", "note", "discharge", "pathology", "med_list",
             "attachment", "other"]
FLOWS = ["none", "spotting", "light", "medium", "heavy"]
DOSE_STATUS = {"taken": "Taken", "skipped": "Skipped", "scheduled": "Not answered yet"}

KIND_TITLES = {"symptom": "symptom", "measurement": "reading", "activity": "activity",
               "sleep": "night of sleep", "condition": "condition",
               "procedure": "procedure", "dose": "dose", "reproductive": "cycle day",
               "document": "document", "note": "note", "medication": "medication",
               "meal": "meal"}


@dataclass
class Field:
    key: str
    label: str
    kind: str = "text"          # text | int | number | choice | date | time | long
    value: object = None
    choices: list = field(default_factory=list)
    required: bool = False
    hint: str = ""


@dataclass
class Entry:
    ref: tuple
    kind: str
    title: str
    fields: list
    delete_label: str = "Delete"
    delete_note: str = "It disappears from every screen and stays in the audit log."

    def values(self) -> dict:
        return {f.key: f.value for f in self.fields}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _prov(con, table, record_id, fld, change_type, *, before=None, after=None, note=None):
    con.execute(
        """insert into provenance (record_table, record_id, field, change_type,
           source_type, value_before_json, value_after_json, note, actor)
           values (?,?,?,?,'user_entered',?,?,?,'local_user')""",
        (table, record_id, fld, change_type,
         json.dumps(before) if before is not None else None,
         json.dumps(after) if after is not None else None, note))


def _event(con, event_id):
    row = con.execute("select * from health_event where event_id=? and "
                      "deleted_at_utc is null", (event_id,)).fetchone()
    if row is None:
        raise ValueError("this entry no longer exists")
    return row


def _hm(t) -> str:
    return (t or "")[:5]


# ---------------------------------------------------------------------------
# reading an entry
# ---------------------------------------------------------------------------
def kind_of(con, ref) -> str:
    what, rid = ref
    if what != "event":
        return what
    row = con.execute("select event_type, event_subtype from health_event "
                      "where event_id=?", (rid,)).fetchone()
    if row is None:
        raise ValueError("this entry no longer exists")
    if row["event_type"] == "clinical_fact":
        is_cond = con.execute("select 1 from condition where event_id=?", (rid,)).fetchone()
        return "condition" if is_cond else "procedure"
    return row["event_type"]


def load(con, ref) -> Entry:
    kind = kind_of(con, ref)
    loader = _LOADERS.get(kind)
    if loader is None:
        raise ValueError(f"a {kind} entry cannot be edited here")
    return loader(con, ref)


def _load_symptom(con, ref):
    e = _event(con, ref[1])
    s = con.execute("select * from symptom_event where event_id=?", (e["event_id"],)).fetchone()
    return Entry(ref, "symptom", s["symptom_name"], [
        Field("name", "Symptom", value=s["symptom_name"], required=True),
        Field("date", "Date", "date", e["local_date"], required=True),
        Field("time", "Time", "time", _hm(e["local_time"])),
        Field("severity", "Severity", "int", s["severity"], hint=SEVERITY_HINT),
        Field("quality", "Feels like", value=s["quality"], hint="sharp, dull, burning…"),
        Field("course", "Course", "choice", s["course"], COURSES),
        Field("intervention", "What I did", value=s["intervention_text"]),
        Field("response", "Did it help", value=s["response_text"]),
        Field("notes", "Notes", "long", e["notes"]),
    ])


def _load_measurement(con, ref):
    e = _event(con, ref[1])
    m = con.execute("select * from measurement where event_id=?", (e["event_id"],)).fetchone()
    value = m["value_num"] if m["value_num"] is not None else m["value_text"]
    return Entry(ref, "measurement", m["analyte"], [
        Field("analyte", "What was measured", value=m["analyte"], required=True),
        Field("value", "Value", value=_num(value), required=True),
        Field("unit", "Unit", value=m["unit"], required=True),
        Field("date", "Date", "date", e["local_date"], required=True),
        Field("time", "Time", "time", _hm(e["local_time"])),
        Field("ref_low", "Normal from", "number", m["ref_low"]),
        Field("ref_high", "Normal to", "number", m["ref_high"]),
        Field("notes", "Notes", "long", e["notes"]),
    ])


def _load_activity(con, ref):
    e = _event(con, ref[1])
    a = con.execute("select * from activity_session where event_id=?",
                    (e["event_id"],)).fetchone()
    return Entry(ref, "activity", a["activity_type"], [
        Field("activity", "Activity", value=a["activity_type"], required=True),
        Field("date", "Date", "date", e["local_date"], required=True),
        Field("time", "Start time", "time", _hm(e["local_time"])),
        Field("minutes", "Minutes", "int", a["duration_minutes"]),
        Field("intensity", "Intensity", "choice", a["intensity"], INTENSITIES),
        Field("steps", "Steps", "int", a["steps"]),
        Field("notes", "Notes", "long", a["notes"]),
    ])


def _load_sleep(con, ref):
    e = _event(con, ref[1])
    s = con.execute("select * from sleep_record where event_id=?", (e["event_id"],)).fetchone()
    wake = _local_of(e["ended_at_utc"], e["tz_name"]) if e["ended_at_utc"] else None
    return Entry(ref, "sleep", f"Night of {e['local_date']}", [
        Field("bed_date", "Bed date", "date", e["local_date"], required=True),
        Field("bed_time", "Bedtime", "time", _hm(e["local_time"]), required=True),
        Field("wake_date", "Wake date", "date", wake[0] if wake else s["wake_local_date"],
              required=True),
        Field("wake_time", "Wake time", "time", wake[1] if wake else "", required=True),
        Field("asleep", "Minutes asleep", "int", s["minutes_asleep"]),
        Field("quality", "Quality", "int", s["quality"], hint="1 to 5"),
        Field("awakenings", "Times woke up", "int", s["awakenings"]),
        Field("notes", "Notes", "long", s["notes"]),
    ])


def _load_condition(con, ref):
    if ref[0] == "event":
        c = con.execute("select * from condition where event_id=?", (ref[1],)).fetchone()
    else:
        c = con.execute("select * from condition where condition_id=?", (ref[1],)).fetchone()
    if c is None or c["deleted_at_utc"]:
        raise ValueError("this entry no longer exists")
    return Entry(("condition", c["condition_id"]), "condition", c["name"], [
        Field("name", "Condition", value=c["name"], required=True),
        Field("status", "Status", "choice", c["status"], CONDITION_STATUS),
        Field("onset", "Since", "date", c["onset_date"]),
        Field("resolved", "Resolved on", "date", c["resolved_date"]),
        Field("severity", "Severity", value=c["severity"]),
        Field("provider", "Doctor", value=c["provider"]),
        Field("notes", "Notes", "long", c["notes"]),
    ])


def _load_procedure(con, ref):
    e = _event(con, ref[1])
    p = con.execute("select * from procedure where event_id=?", (e["event_id"],)).fetchone()
    return Entry(ref, "procedure", p["name"], [
        Field("name", "Procedure", value=p["name"], required=True),
        Field("category", "Kind", "choice", p["category"], PROCEDURE_KINDS),
        Field("date", "Date", "date", e["local_date"], required=True),
        Field("facility", "Where", value=p["facility"]),
        Field("provider", "Doctor", value=p["provider"]),
        Field("findings", "Findings", "long", p["findings_text"]),
        Field("outcome", "Outcome", value=p["outcome_text"]),
        Field("notes", "Notes", "long", p["notes"]),
    ])


def _dose_row(con, event_id):
    return con.execute(
        """select d.*, s.name as substance_name, r.tz_name as reg_tz
             from dose_event d join regimen r on r.regimen_id = d.regimen_id
             join substance s on s.substance_id = r.substance_id
            where d.event_id=?""", (event_id,)).fetchone()


def _load_dose(con, ref):
    e = _event(con, ref[1])
    d = _dose_row(con, e["event_id"])
    zone = d["reg_tz"] or e["tz_name"] or "UTC"
    taken = _local_of(d["taken_at_utc"], zone) if d["taken_at_utc"] else None
    status = "taken" if d["status"] in ("taken", "taken_late") else d["status"]
    when = d["scheduled_local_date"] or e["local_date"]
    choices = ["taken"] if d["is_prn"] else ["taken", "skipped", "scheduled"]
    return Entry(ref, "dose", f"{d['substance_name']} · {when}", [
        Field("status", "Answer", "choice", status if status in DOSE_STATUS else "taken",
              choices, required=True),
        Field("taken_date", "Date taken", "date", taken[0] if taken else when),
        Field("taken_time", "Time taken", "time",
              taken[1] if taken else _hm(d["scheduled_local_time"] or e["local_time"])),
        Field("reason", "Why skipped", value=d["skip_reason"]),
    ],
        delete_label="Delete dose" if d["is_prn"] else "Clear answer",
        delete_note=("Removes this dose. It stays in the audit log." if d["is_prn"] else
                     "A scheduled dose cannot be deleted; this sets it back to "
                     "not answered. To stop the medication use Stop on Medications."))


def _load_reproductive(con, ref):
    e = _event(con, ref[1])
    c = con.execute("select * from cycle_entry where event_id=?", (e["event_id"],)).fetchone()
    return Entry(ref, "reproductive", f"Cycle day {e['local_date']}", [
        Field("flow", "Flow", "choice", c["flow"], FLOWS),
        Field("symptoms", "Symptoms", value=", ".join(json.loads(c["symptoms_json"] or "[]")),
              hint="comma separated"),
        Field("notes", "Notes", "long", c["notes"]),
    ])


def _load_document(con, ref):
    if ref[0] == "event":
        d = con.execute("select * from document where event_id=?", (ref[1],)).fetchone()
    else:
        d = con.execute("select * from document where document_id=?", (ref[1],)).fetchone()
    if d is None or d["deleted_at_utc"]:
        raise ValueError("this entry no longer exists")
    return Entry(("document", d["document_id"]), "document", d["title"], [
        Field("title", "Title", value=d["title"], required=True),
        Field("kind", "Kind", "choice", d["kind"], DOC_KINDS),
        Field("doc_date", "Date", "date", d["doc_date"]),
        Field("provider", "Doctor", value=d["provider"]),
        Field("facility", "Where", value=d["facility"]),
        Field("notes", "Notes", "long", d["notes"]),
    ], delete_note="The document leaves your records. The file is kept in the app's "
                   "data folder and the entry stays in the audit log.")


def _load_note(con, ref):
    e = _event(con, ref[1])
    return Entry(ref, "note", "Note", [
        Field("date", "Date", "date", e["local_date"], required=True),
        Field("time", "Time", "time", _hm(e["local_time"])),
        Field("notes", "Note", "long", e["notes"], required=True),
    ])


def _load_medication(con, ref):
    s = con.execute("select * from substance where substance_id=?", (ref[1],)).fetchone()
    if s is None or s["deleted_at_utc"]:
        raise ValueError("this medication no longer exists")
    return Entry(ref, "medication", s["name"], [
        Field("name", "Name", value=s["name"], required=True),
        Field("strength", "Strength", value=s["strength"], hint="as printed, e.g. 10 mg"),
        Field("indication", "What it's for", value=s["indication"]),
        Field("prescriber", "Prescribed by", value=s["prescriber"]),
        Field("notes", "Notes", "long", s["notes"]),
    ], delete_label="Delete medication",
        delete_note="For a medication added by mistake: it and its doses disappear "
                    "from every screen. To record that you stopped taking it, use Stop.")


_LOADERS = {"symptom": _load_symptom, "measurement": _load_measurement,
            "activity": _load_activity, "sleep": _load_sleep,
            "condition": _load_condition, "procedure": _load_procedure,
            "dose": _load_dose, "reproductive": _load_reproductive,
            "document": _load_document, "note": _load_note,
            "medication": _load_medication}


# ---------------------------------------------------------------------------
# checking what the user typed
# ---------------------------------------------------------------------------
def _num(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _local_of(utc_text: str, zone: str):
    from zoneinfo import ZoneInfo
    dt = datetime.fromisoformat(utc_text.replace("Z", "+00:00")).astimezone(ZoneInfo(zone))
    return dt.date().isoformat(), dt.strftime("%H:%M")


def clean(entry: Entry, raw: dict) -> dict:
    """Typed text -> stored values. Raises ValueError naming the field."""
    out = {}
    for f in entry.fields:
        v = raw.get(f.key, f.value)
        if isinstance(v, str):
            v = v.strip()
        if v in ("", None):
            if f.required:
                raise ValueError(f"{f.label} can't be empty")
            out[f.key] = None
            continue
        if f.kind == "int":
            try:
                v = int(str(v))
            except ValueError:
                raise ValueError(f"{f.label} must be a whole number") from None
        elif f.kind == "number":
            try:
                v = float(str(v))
            except ValueError:
                raise ValueError(f"{f.label} must be a number") from None
        elif f.kind == "date":
            try:
                v = datetime.strptime(str(v), "%Y-%m-%d").date().isoformat()
            except ValueError:
                raise ValueError(f"{f.label} must be a date like 2026-11-15") from None
        elif f.kind == "time":
            v = _parse_time(str(v), f.label)
        elif f.kind == "choice" and f.choices and v not in f.choices:
            raise ValueError(f"{f.label}: choose one of {', '.join(f.choices)}")
        out[f.key] = v
    return out


def _parse_time(text: str, what: str) -> str:
    t = text.strip().lower().replace(".", "")
    for fmt in ("%H:%M", "%H%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            return datetime.strptime(t, fmt).strftime("%H:%M")
        except ValueError:
            continue
    raise ValueError(f"{what} must be a time like 08:30 or 8:30 pm")


def changed(entry: Entry, values: dict) -> dict:
    """Only the fields whose cleaned value differs from what is stored."""
    before = clean(entry, {})
    return {k: v for k, v in values.items() if v != before.get(k)}


# ---------------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------------
def save(con, ref, raw: dict) -> dict:
    """Apply the edits in one transaction. Returns the names of changed fields."""
    entry = load(con, ref)
    values = clean(entry, raw)
    diff = changed(entry, values)
    if not diff:
        return {"changed": []}
    with tx(con):
        _SAVERS[entry.kind](con, entry, values, diff)
    return {"changed": sorted(diff), "kind": entry.kind}


def _set(con, table, key_col, key, cols: dict, *, prov_table=None, prov_id=None):
    """Update columns and log each one: before and after."""
    if not cols:
        return
    old = con.execute(f"select * from {table} where {key_col}=?", (key,)).fetchone()
    con.execute(f"update {table} set " + ", ".join(f"{c}=?" for c in cols)
                + f" where {key_col}=?", list(cols.values()) + [key])
    for c, v in cols.items():
        if c in ("updated_at_utc",):
            continue
        _prov(con, prov_table or table, prov_id if prov_id is not None else key, c,
              "correction", before=old[c], after=v, note="edited in the app")


def _move_event(con, event_id, local_date, local_time, *, keep_length=False):
    """New wall-clock date/time -> new UTC instant, offset and (optionally) end."""
    e = _event(con, event_id)
    zone = e["tz_name"] or "UTC"
    t = local_time or "00:00"
    stamp = resolve(parse_local(f"{local_date} {t}"), zone)
    cols = {"local_date": stamp.local_date,
            "local_time": (stamp.local_time if local_time else e["local_time"]),
            "occurred_at_utc": stamp.occurred_at_utc,
            "tz_offset_minutes": stamp.tz_offset_minutes}
    if keep_length and e["ended_at_utc"]:
        length = (_dt(e["ended_at_utc"]) - _dt(e["occurred_at_utc"]))
        cols["ended_at_utc"] = _utc(_dt(stamp.occurred_at_utc) + length)
    cols = {k: v for k, v in cols.items() if v != e[k]}
    _set(con, "health_event", "event_id", event_id, cols)
    return stamp


def _dt(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _when_changed(diff, *keys):
    return any(k in diff for k in keys)


def _save_symptom(con, entry, v, diff):
    eid = entry.ref[1]
    if v["severity"] is not None and not 0 <= v["severity"] <= 10:
        raise ValueError("Severity must be from 0 to 10")
    sid = con.execute("select symptom_event_id from symptom_event where event_id=?",
                      (eid,)).fetchone()[0]
    cols = {}
    for key, col in (("name", "symptom_name"), ("severity", "severity"),
                     ("quality", "quality"), ("course", "course"),
                     ("intervention", "intervention_text"), ("response", "response_text")):
        if key in diff:
            cols[col] = v[key]
    if "course" in diff and v["course"] == "resolved":
        cols["resolved_at_utc"] = _now()
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "symptom_event", "symptom_event_id", sid, cols)
    if _when_changed(diff, "date", "time"):
        _move_event(con, eid, v["date"], v["time"])
    if "notes" in diff:
        _set(con, "health_event", "event_id", eid, {"notes": v["notes"]})


def _flag(value, low, high):
    if value is None or (low is None and high is None):
        return None
    if low is not None and value < low:
        return "L"
    if high is not None and value > high:
        return "H"
    return "N"


def _save_measurement(con, entry, v, diff):
    eid = entry.ref[1]
    m = con.execute("select * from measurement where event_id=?", (eid,)).fetchone()
    lo, hi = v["ref_low"], v["ref_high"]
    if lo is not None and hi is not None and lo > hi:
        raise ValueError("Normal from must not be above Normal to")
    try:
        num, text = float(v["value"]), None
    except (TypeError, ValueError):
        num, text = None, v["value"]
    if text is not None and (lo is not None or hi is not None):
        raise ValueError("A normal range needs a numeric value")
    cols = {}
    if "analyte" in diff:
        cols["analyte"] = v["analyte"]
    if "value" in diff:
        cols["value_num"], cols["value_text"] = num, text
    if "unit" in diff:
        cols["unit"] = v["unit"]
        # a stored conversion was for the old unit; the range is for this one
        cols["canonical_value"] = cols["canonical_unit"] = None
    if "value" in diff:
        cols["canonical_value"] = cols["canonical_unit"] = None
    if "ref_low" in diff:
        cols["ref_low"] = lo
    if "ref_high" in diff:
        cols["ref_high"] = hi
    if lo is not None or hi is not None:
        cols["ref_unit"] = v["unit"]
        if "ref_low" in diff or "ref_high" in diff:
            cols["ref_text"] = None
    elif m["ref_unit"] is not None and "unit" in diff:
        cols["ref_unit"] = v["unit"]
    if _when_changed(diff, "value", "ref_low", "ref_high") or \
            (m["abnormal_flag"] is None and num is not None):
        flag = _flag(num, lo, hi)
        cols["abnormal_flag"] = flag
        cols["flag_source"] = "derived" if flag else None
    # editing a value read from a document is the user's confirmation of it
    if m["verification_status"] == "unverified":
        cols["verification_status"] = "confirmed"
    cols = {k: val for k, val in cols.items() if val != m[k]}
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "measurement", "measurement_id", m["measurement_id"], cols)
    if m["verification_status"] == "unverified":
        con.execute("update health_event set verification_status='confirmed' "
                    "where event_id=?", (eid,))
    if _when_changed(diff, "date", "time"):
        _move_event(con, eid, v["date"], v["time"])
    if "notes" in diff:
        _set(con, "health_event", "event_id", eid, {"notes": v["notes"]})


def _save_activity(con, entry, v, diff):
    eid = entry.ref[1]
    a = con.execute("select * from activity_session where event_id=?", (eid,)).fetchone()
    for k in ("minutes", "steps"):
        if v[k] is not None and v[k] < (1 if k == "minutes" else 0):
            raise ValueError(f"{k.capitalize()} must be more than 0")
    cols = {}
    for key, col in (("activity", "activity_type"), ("minutes", "duration_minutes"),
                     ("intensity", "intensity"), ("steps", "steps"), ("notes", "notes")):
        if key in diff:
            cols[col] = v[key]
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "activity_session", "activity_id", a["activity_id"], cols)
    ev = {}
    if "activity" in diff:
        ev["event_subtype"] = v["activity"]
    if "notes" in diff:
        ev["notes"] = v["notes"]
    _set(con, "health_event", "event_id", eid, ev)
    if _when_changed(diff, "date", "time"):
        _move_event(con, eid, v["date"], v["time"])
    if _when_changed(diff, "date", "time", "minutes"):
        e = _event(con, eid)
        end = (_utc(_dt(e["occurred_at_utc"]) + timedelta(minutes=v["minutes"]))
               if v["minutes"] and e["local_time"] else None)
        if end != e["ended_at_utc"]:
            _set(con, "health_event", "event_id", eid, {"ended_at_utc": end})


def _save_sleep(con, entry, v, diff):
    eid = entry.ref[1]
    s = con.execute("select * from sleep_record where event_id=?", (eid,)).fetchone()
    e = _event(con, eid)
    zone = e["tz_name"] or "UTC"
    bed = resolve(parse_local(f"{v['bed_date']} {v['bed_time']}"), zone)
    wake = resolve(parse_local(f"{v['wake_date']} {v['wake_time']}"), zone)
    if wake.occurred_at_utc <= bed.occurred_at_utc:
        raise ValueError("Wake time must be after bedtime")
    span = int((_dt(wake.occurred_at_utc) - _dt(bed.occurred_at_utc)).total_seconds() // 60)
    asleep = v["asleep"]
    if asleep is not None and asleep <= 0:
        raise ValueError("Minutes asleep must be more than 0")
    if v["quality"] is not None and not 1 <= v["quality"] <= 5:
        raise ValueError("Quality must be from 1 to 5")
    in_bed = s["minutes_in_bed"]
    if _when_changed(diff, "bed_date", "bed_time", "wake_date", "wake_time") and in_bed:
        in_bed = span
    if asleep is not None and in_bed is not None and asleep > in_bed:
        raise ValueError(f"Minutes asleep can't be more than the {in_bed} minutes in bed")
    cols = {}
    for key, col in (("asleep", "minutes_asleep"), ("quality", "quality"),
                     ("awakenings", "awakenings"), ("notes", "notes")):
        if key in diff:
            cols[col] = v[key]
    if in_bed != s["minutes_in_bed"]:
        cols["minutes_in_bed"] = in_bed
    if wake.local_date != s["wake_local_date"]:
        cols["wake_local_date"] = wake.local_date
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "sleep_record", "sleep_id", s["sleep_id"], cols)
    ev = {"occurred_at_utc": bed.occurred_at_utc, "ended_at_utc": wake.occurred_at_utc,
          "local_date": bed.local_date, "local_time": bed.local_time,
          "tz_offset_minutes": bed.tz_offset_minutes}
    if "notes" in diff:
        ev["notes"] = v["notes"]
    _set(con, "health_event", "event_id", eid, {k: x for k, x in ev.items() if x != e[k]})


def _save_condition(con, entry, v, diff):
    cid = entry.ref[1]
    c = con.execute("select * from condition where condition_id=?", (cid,)).fetchone()
    if v["onset"] and v["resolved"] and v["resolved"] < v["onset"]:
        raise ValueError("Resolved on can't be before Since")
    cols = {}
    for key, col in (("name", "name"), ("status", "status"), ("severity", "severity"),
                     ("provider", "provider"), ("notes", "notes"),
                     ("resolved", "resolved_date")):
        if key in diff:
            cols[col] = v[key]
    if "onset" in diff:
        cols["onset_date"] = v["onset"]
        cols["onset_precision"] = "day" if v["onset"] else "unknown"
        if c["event_id"] and v["onset"]:
            _move_event(con, c["event_id"], v["onset"], None)
        elif c["event_id"] and not v["onset"]:
            # no date any more: the condition leaves the timeline, keeps its history
            con.execute("update health_event set deleted_at_utc=? where event_id=?",
                        (_now(), c["event_id"]))
            _prov(con, "health_event", c["event_id"], "*", "deletion",
                  note="condition date removed")
            cols["event_id"] = None
        elif v["onset"]:
            stamp = resolve(parse_local(f"{v['onset']} 00:00"), "America/Chicago")
            from .clinical import _event as new_event
            cols["event_id"] = new_event(con, "clinical_fact", stamp, subtype="condition")
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "condition", "condition_id", cid, cols)


def _save_procedure(con, entry, v, diff):
    eid = entry.ref[1]
    p = con.execute("select * from procedure where event_id=?", (eid,)).fetchone()
    cols = {}
    for key, col in (("name", "name"), ("category", "category"), ("facility", "facility"),
                     ("provider", "provider"), ("findings", "findings_text"),
                     ("outcome", "outcome_text"), ("notes", "notes")):
        if key in diff:
            cols[col] = v[key]
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "procedure", "procedure_id", p["procedure_id"], cols)
    if "category" in diff:
        _set(con, "health_event", "event_id", eid,
             {"event_subtype": v["category"] or "procedure"})
    if "date" in diff:
        _move_event(con, eid, v["date"], None)


def _save_dose(con, entry, v, diff):
    eid = entry.ref[1]
    d = _dose_row(con, eid)
    e = _event(con, eid)
    zone = d["reg_tz"] or e["tz_name"] or "UTC"
    status = v["status"]
    cols = {}
    if status == "taken":
        day = v["taken_date"] or d["scheduled_local_date"] or e["local_date"]
        if not v["taken_time"]:
            raise ValueError("Time taken can't be empty for a taken dose")
        taken = resolve(parse_local(f"{day} {v['taken_time']}"), zone).occurred_at_utc
        late = bool(d["scheduled_at_utc"] and not d["is_prn"]
                    and taken > d["scheduled_at_utc"])
        cols = {"status": "taken_late" if late else "taken", "taken_at_utc": taken,
                "skip_reason": None}
        if d["is_prn"]:
            _move_event(con, eid, day, v["taken_time"])
    elif status == "skipped":
        cols = {"status": "skipped", "taken_at_utc": None, "skip_reason": v["reason"]}
    else:
        cols = {"status": "scheduled", "taken_at_utc": None, "skip_reason": None,
                "amount_taken": None, "unit_taken": None}
    cols = {k: x for k, x in cols.items() if x != d[k]}
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "dose_event", "dose_event_id", d["dose_event_id"], cols)


def _save_reproductive(con, entry, v, diff):
    from . import cycle
    e = _event(con, entry.ref[1])
    syms = [s for s in (v["symptoms"] or "").split(",") if s.strip()]
    cycle.log_entry(con, datetime.strptime(e["local_date"], "%Y-%m-%d").date(),
                    e["tz_name"] or "UTC", flow=v["flow"], symptoms=syms, notes=v["notes"])


def _save_document(con, entry, v, diff):
    did = entry.ref[1]
    cols = {}
    for key, col in (("title", "title"), ("kind", "kind"), ("doc_date", "doc_date"),
                     ("provider", "provider"), ("facility", "facility"), ("notes", "notes")):
        if key in diff:
            cols[col] = v[key]
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "document", "document_id", did, cols)
    ev = con.execute("select event_id from document where document_id=?", (did,)).fetchone()[0]
    if ev and "doc_date" in diff and v["doc_date"]:
        _move_event(con, ev, v["doc_date"], None)


def _save_note(con, entry, v, diff):
    eid = entry.ref[1]
    if "notes" in diff:
        _set(con, "health_event", "event_id", eid, {"notes": v["notes"]})
    if _when_changed(diff, "date", "time"):
        _move_event(con, eid, v["date"], v["time"])


def _save_medication(con, entry, v, diff):
    sid = entry.ref[1]
    cols = {k: v[k] for k in ("name", "strength", "indication", "prescriber", "notes")
            if k in diff}
    if cols:
        cols["updated_at_utc"] = _now()
    _set(con, "substance", "substance_id", sid, cols)


_SAVERS = {"symptom": _save_symptom, "measurement": _save_measurement,
           "activity": _save_activity, "sleep": _save_sleep,
           "condition": _save_condition, "procedure": _save_procedure,
           "dose": _save_dose, "reproductive": _save_reproductive,
           "document": _save_document, "note": _save_note,
           "medication": _save_medication}


# ---------------------------------------------------------------------------
# deleting
# ---------------------------------------------------------------------------
def _soft_delete_event(con, event_id, note):
    con.execute("update health_event set deleted_at_utc=? where event_id=? "
                "and deleted_at_utc is null", (_now(), event_id))
    _prov(con, "health_event", event_id, "*", "deletion", note=note)


def delete(con, ref) -> dict:
    """Soft delete. Returns what happened, in words the status line can use."""
    kind = kind_of(con, ref)
    if kind == "meal":
        from . import corrections
        corrections.delete_event(con, ref[1])
        return {"kind": kind, "deleted": True,
                "message": "Deleted the meal · it stays in the audit log"}
    entry = load(con, ref)          # refuses an entry that is already gone
    what, rid = entry.ref
    now = _now()
    with tx(con):
        if kind == "dose":
            d = _dose_row(con, rid)
            if d["is_prn"]:
                _soft_delete_event(con, rid, "dose removed by the user")
            else:
                _set(con, "dose_event", "dose_event_id", d["dose_event_id"],
                     {"status": "scheduled", "taken_at_utc": None, "skip_reason": None,
                      "amount_taken": None, "unit_taken": None})
                return {"kind": kind, "cleared": True,
                        "message": "Dose set back to not answered · change logged"}
        elif kind == "condition":
            c = con.execute("select event_id from condition where condition_id=?",
                            (rid,)).fetchone()
            con.execute("update condition set deleted_at_utc=? where condition_id=?",
                        (now, rid))
            _prov(con, "condition", rid, "*", "deletion", note="removed by the user")
            if c["event_id"]:
                _soft_delete_event(con, c["event_id"], "condition removed by the user")
        elif kind == "document":
            d = con.execute("select event_id from document where document_id=?",
                            (rid,)).fetchone()
            con.execute("update document set deleted_at_utc=? where document_id=?",
                        (now, rid))
            _prov(con, "document", rid, "*", "deletion", note="removed by the user")
            if d["event_id"]:
                _soft_delete_event(con, d["event_id"], "document removed by the user")
        elif kind == "medication":
            today = datetime.now().date().isoformat()
            con.execute("""update substance set deleted_at_utc=?, status='discontinued',
                           discontinued_on=? where substance_id=?""", (now, today, rid))
            con.execute("""update regimen set status='discontinued',
                           ends_on=max(starts_on, ?) where substance_id=?
                           and status='active'""", (today, rid))
            _prov(con, "substance", rid, "*", "deletion",
                  note="medication removed by the user")
            for (eid,) in con.execute(
                    """select d.event_id from dose_event d
                         join regimen r on r.regimen_id = d.regimen_id
                         join health_event e on e.event_id = d.event_id
                        where r.substance_id=? and e.deleted_at_utc is null""",
                    (rid,)).fetchall():
                _soft_delete_event(con, eid, "medication removed by the user")
        else:
            table = {"activity": ("activity_session", "activity_id"),
                     "sleep": ("sleep_record", "sleep_id"),
                     "procedure": ("procedure", "procedure_id"),
                     "reproductive": ("cycle_entry", None)}.get(kind)
            if table:
                tname, key = table
                con.execute(f"update {tname} set deleted_at_utc=? where event_id=?",
                            (now, rid))
                if key:
                    pk = con.execute(f"select {key} from {tname} where event_id=?",
                                     (rid,)).fetchone()[0]
                    _prov(con, tname, pk, "*", "deletion", note="removed by the user")
            _soft_delete_event(con, rid, f"{kind} removed by the user")
    title = KIND_TITLES.get(kind, "entry")
    return {"kind": kind, "deleted": True,
            "message": f"Deleted the {title} · it stays in the audit log"}
