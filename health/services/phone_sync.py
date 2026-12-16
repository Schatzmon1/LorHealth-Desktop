"""Phone sync: the iPhone pocket logger and this desktop exchange files, never
network traffic.

Two file kinds move, both sealed with a passphrase the person chooses on the
phone and types again here:

* phone -> PC  ("Send to PC"): every entry the phone holds, with a revision
  number and a deleted flag. Importing is a preview first: nothing is written
  until the person ticks what to keep and presses Import.
* PC -> phone  ("Set up phone"): active medications, the person's own foods
  and recently used foods, so the phone can offer them.

Container ``LHP1`` (the same bytes the phone's WebCrypto produces):

    magic "LHP1" | kind 1 ("E" phone export, "S" PC setup) | salt 16 |
    iterations uint32 big-endian | nonce 12 | AES-256-GCM ciphertext+tag

The key is PBKDF2-HMAC-SHA256(passphrase, salt, iterations). The 37-byte header
is the AEAD's associated data, so a changed iteration count or a swapped kind
fails authentication instead of decrypting to something else.

Re-importing is idempotent. Each imported event gets an origin provenance row
``source_ref = "phone:<entry id>"`` carrying the phone revision. The same
revision again is skipped; a newer one replaces the event (soft delete of the
old one, insert of the new one); a phone deletion soft-deletes it here.

A spoken note ("Say it", type ``say``) is free words. It is read here by the
dictation reader into ordinary entries, each mapped as ``phone:<note id>~<n>``,
and shown in the same preview with the words it came from. Sentences that
could not be read appear as rows that cannot be imported, with the reason.
"""
from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from ..db.connection import tx
from ..domain.timeutil import parse_local, resolve
from . import clinical, corrections, meds, records
from . import nutrition as ns

MAGIC = b"LHP1"
KIND_EXPORT = b"E"
KIND_SETUP = b"S"
ITERATIONS = 600_000
HEADER_LEN = 4 + 1 + 16 + 4 + 12
MAX_ITERATIONS = 5_000_000          # a hostile file must not hang the import

#: phone reading kind -> (analyte, default unit); blood pressure is two rows
READINGS = {
    "weight": ("Weight", "lb"),
    "pulse": ("Pulse", "bpm"),
    "glucose": ("Glucose", "mg/dL"),
    "temperature": ("Temperature", "°F"),
    "oxygen": ("Oxygen saturation", "%"),
    "bp": (("Systolic BP", "Diastolic BP"), "mmHg"),
}
TYPES = ("meal", "water", "symptom", "dose", "reading", "activity", "sleep", "period")
FLOW_LABEL = {"spotting": "spotting", "light": "light flow", "medium": "medium flow",
              "heavy": "heavy flow", "none": "no flow"}
INTENSITIES = ("light", "moderate", "vigorous")


class SyncError(ValueError):
    """A file that cannot be read: wrong passphrase, damaged, or not ours."""


# ---------------------------------------------------------------------------
# sealing
# ---------------------------------------------------------------------------
def _key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt,
                      iterations=iterations).derive(passphrase.encode("utf-8"))


def seal(payload: dict, passphrase: str, kind: bytes = KIND_SETUP,
         iterations: int = ITERATIONS) -> bytes:
    if not passphrase:
        raise SyncError("a passphrase is needed")
    salt, nonce = os.urandom(16), os.urandom(12)
    header = MAGIC + kind + salt + struct.pack(">I", iterations) + nonce
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    return header + AESGCM(_key(passphrase, salt, iterations)).encrypt(nonce, body, header)


# Chrome on Android shares only some file types (pictures, PDFs, text...), so
# the phone can wrap the same locked bytes as text. Nothing about the
# encryption changes: the letters between the markers are the LHP1 bytes in
# base64, and they decode to exactly what the binary file would hold.
ARMOR_BEGIN = b"-----BEGIN LOR HEALTH FILE-----"
ARMOR_END = b"-----END LOR HEALTH FILE-----"


def armor(blob: bytes) -> bytes:
    import base64
    text = base64.b64encode(blob)
    lines = b"\n".join(text[i:i + 76] for i in range(0, len(text), 76))
    return (b"Lor Health phone file, locked with your passphrase.\n"
            b"Import it on the PC: Phone > Choose the file from the phone.\n\n"
            + ARMOR_BEGIN + b"\n" + lines + b"\n" + ARMOR_END + b"\n")


def dearmor(data: bytes) -> bytes:
    """The locked bytes, whether the file is binary or the text form."""
    if data[:4] == MAGIC:
        return data
    start, end = data.find(ARMOR_BEGIN), data.find(ARMOR_END)
    if start < 0 or end < start:
        return data
    import base64
    import binascii
    body = b"".join(data[start + len(ARMOR_BEGIN):end].split())
    try:
        return base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError):
        raise SyncError("This phone file was damaged on the way (its text was "
                        "changed). Send it again from the phone.") from None


def unseal(blob: bytes, passphrase: str, kind: bytes = KIND_EXPORT) -> dict:
    blob = dearmor(blob)
    if len(blob) < HEADER_LEN + 16 or blob[:4] != MAGIC:
        raise SyncError("This is not a file from the phone app.")
    if blob[4:5] != kind:
        raise SyncError("This file goes the other way: it was made by the PC "
                        "for the phone." if kind == KIND_EXPORT else
                        "This file was made by the phone, not by the PC.")
    salt, nonce = blob[5:21], blob[25:37]
    (iterations,) = struct.unpack(">I", blob[21:25])
    if not 10_000 <= iterations <= MAX_ITERATIONS:
        raise SyncError("This file's settings look damaged.")
    try:
        body = AESGCM(_key(passphrase, salt, iterations)).decrypt(
            nonce, blob[HEADER_LEN:], blob[:HEADER_LEN])
    except InvalidTag:
        raise SyncError("Wrong passphrase, or the file was damaged on the way.") from None
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise SyncError("The file opened but its contents are not readable.") from None


def read_export(path, passphrase: str) -> dict:
    data = unseal(Path(path).read_bytes(), passphrase, KIND_EXPORT)
    if data.get("format") != "lor-phone" or not isinstance(data.get("entries"), list):
        raise SyncError("The file opened but is not a phone export.")
    if int(data.get("version", 0)) > 1:
        raise SyncError("This file comes from a newer phone app. Update the desktop app first.")
    return data


# ---------------------------------------------------------------------------
# PC -> phone
# ---------------------------------------------------------------------------
def _kcal(nutrients_json: str):
    try:
        v = json.loads(nutrients_json or "{}").get("energy_kcal", {}).get("amt")
        return None if v is None else round(float(v), 2)
    except (ValueError, AttributeError):
        return None


def setup_payload(con, tz_name: str, food_limit: int = 300) -> dict:
    meds_out = []
    for r in meds.current_regimens(con):
        times = json.loads(r["times_local_json"] or "[]")
        sub = con.execute("select strength from substance where substance_id=?",
                          (r["substance_id"],)).fetchone()
        meds_out.append({
            "regimen_id": int(r["regimen_id"]), "name": r["substance_name"],
            "strength": sub["strength"] if sub else None,
            "amount": r["dose_amount"], "unit": r["dose_unit"],
            "schedule": r["schedule_kind"], "times": [str(t)[:5] for t in times]})
    # the person's own foods first, then whatever was eaten most recently
    rows = con.execute(
        """select f.*, max(e.occurred_at_utc) as last_used
             from food f
             left join meal_item mi on mi.food_id = f.food_id and mi.voided_at_utc is null
             left join health_event e on e.event_id = mi.event_id and e.deleted_at_utc is null
            where f.deleted_at_utc is null
              and (f.kind in ('custom','label','recipe') or e.event_id is not null)
            group by f.food_id
            order by (f.kind in ('custom','label','recipe')) desc, last_used desc
            limit ?""", (food_limit,)).fetchall()
    foods = []
    for f in rows:
        if (f["name"] or "").lower() == "water" and f["basis_unit"] == "mL":
            continue                      # the phone has its own water buttons
        foods.append({
            "code": f["source_code"] or f"food:{f['food_id']}",
            "name": f["name"], "brand": f["brand"],
            "basis": f["basis_amount"], "basis_unit": f["basis_unit"],
            "kcal": _kcal(f["nutrients_json"]),
            "servings": [[s.get("label"), s.get("grams")]
                         for s in json.loads(f["servings_json"] or "[]")]})
    symptoms = [r[0] for r in con.execute(
        """select s.symptom_name from symptom_event s join health_event e
           on e.event_id=s.event_id where e.deleted_at_utc is null
           group by lower(s.symptom_name) order by max(e.occurred_at_utc) desc
           limit 20""")]
    return {"format": "lor-pc-setup", "version": 1,
            "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tz": tz_name, "meds": meds_out, "foods": foods, "symptoms": symptoms,
            "periods": _cycle_on(con)}


def _cycle_on(con) -> bool:
    """Whether Reproductive health is turned on: the phone then shows its
    Period button by itself."""
    from . import cycle as CY
    try:
        return bool(CY.is_on(con))
    except Exception:
        return False


def write_setup(con, path, passphrase: str, tz_name: str) -> dict:
    payload = setup_payload(con, tz_name)
    Path(path).write_bytes(seal(payload, passphrase, KIND_SETUP))
    return {"meds": len(payload["meds"]), "foods": len(payload["foods"]),
            "path": str(path)}


# ---------------------------------------------------------------------------
# phone -> PC: plan
# ---------------------------------------------------------------------------
@dataclass
class Change:
    entry: dict
    action: str                 # add | update | delete | skip | cannot
    summary: str
    when: str
    problem: str = ""
    event_id: int | None = None  # the desktop event this entry maps to now
    selected: bool = field(default=True)


def _also(con, event_id: int, source: str = "phone") -> list[int]:
    """The other events written for the same phone entry (a blood pressure's
    bottom number), as recorded on the mapping row."""
    row = con.execute(
        """select value_after_json from provenance where record_table='health_event'
           and record_id=? and change_type='origin' and source_ref like ?
           order by provenance_id desc limit 1""", (event_id, source + ":%")).fetchone()
    return [int(x) for x in json.loads(row[0] or "{}").get("also", [])] if row else []


def _imported(con, entry_id: str, source: str = "phone"):
    """(event_id, rev, deleted?) of the latest import of this phone entry."""
    row = con.execute(
        """select p.record_id, p.value_after_json, e.deleted_at_utc
             from provenance p left join health_event e on e.event_id = p.record_id
            where p.record_table='health_event' and p.change_type='origin'
              and p.source_ref=? order by p.provenance_id desc limit 1""",
        (f"{source}:{entry_id}",)).fetchone()
    if row is None:
        return None
    rev = json.loads(row[1] or "{}").get("rev", 0)
    return int(row[0]), int(rev), row[2] is not None


def _num(v, what: str, lo=None, hi=None) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise SyncError(f"{what} is missing") from None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise SyncError(f"{what} {v} is out of range")
    return x


def _fmt(x) -> str:
    x = float(x)
    return str(int(x)) if x.is_integer() else f"{x:g}"


def describe(entry: dict) -> str:
    d, t = entry.get("data") or {}, entry.get("type")
    if t == "meal":
        names = ", ".join(f"{_fmt(i.get('quantity', 1))} {i.get('unit', '')} {i.get('name', '')}"
                          .replace("  ", " ") for i in d.get("items", []))
        return f"{(d.get('meal') or 'meal').title()}: {names}"
    if t == "water":
        return f"Water {_fmt(d.get('ml', 0))} mL"
    if t == "symptom":
        sev = d.get("severity")
        return f"Symptom: {d.get('name', '')}" + (f" ({sev}/10)" if sev is not None else "")
    if t == "dose":
        verb = "skipped" if d.get("status") == "skipped" else "taken"
        return f"Dose {verb}: {d.get('name', '')}"
    if t == "medication":
        return "Medication: " + med_label(d)
    if t == "reading":
        kind = d.get("kind")
        if kind == "bp":
            return f"Blood pressure {_fmt(d.get('value', 0))}/{_fmt(d.get('value2', 0))}"
        name = READINGS.get(kind, (kind, ""))[0]
        return f"{name} {_fmt(d.get('value', 0))} {d.get('unit') or READINGS.get(kind, ('', ''))[1]}"
    if t == "activity":
        return f"Activity: {d.get('activity', '')} {_fmt(d.get('minutes', 0))} min"
    if t == "sleep":
        return f"Sleep {d.get('bed_time', '')} to {entry.get('time', '')}"
    if t == "period":
        bits = [FLOW_LABEL.get(d.get("flow"), "")] + list(d.get("symptoms") or [])
        return "Period: " + (", ".join(b for b in bits if b) or "day logged")
    return t or "entry"


def _check(con, entry: dict) -> None:
    """Raise SyncError with a plain sentence when the entry cannot go in."""
    t, d = entry.get("type"), entry.get("data") or {}
    if t not in TYPES:
        raise SyncError(f"unknown kind of entry {t!r}")
    try:
        datetime.strptime(f"{entry.get('date')} {entry.get('time')}", "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        raise SyncError("the date or time is not readable") from None
    if t == "meal":
        if not d.get("items"):
            raise SyncError("the meal has no foods")
        for it in d["items"]:
            _num(it.get("quantity"), "amount", 0.0001)
            code = it.get("code")
            if code and not _known_food(con, code):
                raise SyncError(f"{it.get('name') or code} is not in this PC's food list")
            if not it.get("code") and it.get("kcal") is None and not it.get("name"):
                raise SyncError("a food has no name")
    elif t == "water":
        _num(d.get("ml"), "water amount", 1, 10000)
    elif t == "symptom":
        if not (d.get("name") or "").strip():
            raise SyncError("the symptom has no name")
        if d.get("severity") is not None:
            _num(d["severity"], "severity", 0, 10)
    elif t == "dose":
        _regimen_for(con, d, entry["date"])
    elif t == "reading":
        if d.get("kind") not in READINGS:
            raise SyncError(f"unknown reading {d.get('kind')!r}")
        _num(d.get("value"), "value")
        if d["kind"] == "bp":
            _num(d.get("value2"), "bottom number")
    elif t == "activity":
        if not (d.get("activity") or "").strip():
            raise SyncError("the activity has no name")
        _num(d.get("minutes"), "minutes", 1, 1440)
    elif t == "sleep":
        bed, wake = _sleep_times(entry)
        if wake <= bed:
            raise SyncError("wake time is not after bedtime")
    elif t == "period":
        from . import cycle as CY
        flow = d.get("flow")
        if flow is not None and flow not in CY.FLOWS:
            raise SyncError(f"unknown flow {flow!r}")
        if flow is None and not d.get("symptoms") and not (d.get("note") or "").strip():
            raise SyncError("the period day has no flow, symptom or note")


def _known_food(con, code: str) -> bool:
    if code.startswith("food:"):
        return con.execute("select 1 from food where food_id=?",
                           (int(code[5:]) if code[5:].isdigit() else -1,)).fetchone() is not None
    return con.execute("select 1 from food where source_code=?", (code,)).fetchone() is not None


def _regimen_for(con, d: dict, on_date: str):
    rid = d.get("regimen_id")
    name = (d.get("name") or "").strip().lower()
    rows = meds.current_regimens(con)
    for r in rows:
        if rid is not None and int(r["regimen_id"]) == int(rid):
            return r
    # the regimen may have been changed since the phone was set up: match by name,
    # or by a name the person told the PC means this medication
    real = med_aliases().get(name, name)
    for r in rows:
        if r["substance_name"].strip().lower() in (name, real):
            return r
    old = con.execute(
        """select r.* , s.name as substance_name from regimen r join substance s
           on s.substance_id=r.substance_id where r.regimen_id=?""",
        (rid,)).fetchone() if rid is not None else None
    if old is not None and old["starts_on"] <= on_date:
        return old
    raise SyncError(f"{UNKNOWN_MED} {d.get('name')!r} on the PC yet. "
                    "Add it with the button above, or under Medications")


# ---------------------------------------------------------------------------
# medications the PC does not know yet: added from the import itself
# ---------------------------------------------------------------------------
UNKNOWN_MED = "no medication called"
ALIAS_KEY = "medication_aliases"
ADDED_NOTE = "added while importing from the phone"
KINDS = (("prescription", "Prescription"), ("otc", "Over the counter"),
         ("supplement", "Supplement"), ("vitamin_mineral", "Vitamin or mineral"))
_VITAMIN = ("vitamin", "calcium", "magnesium", "iron", "zinc", "potassium", "b12",
            "folic", "folate", "multivitamin")
_SUPPLEMENT = ("fish oil", "omega", "probiotic", "melatonin", "turmeric", "fiber",
               "collagen", "glucosamine", "coq10", "supplement", "elderberry")
_OTC = ("tylenol", "acetaminophen", "ibuprofen", "advil", "motrin", "aleve", "naproxen",
        "aspirin", "benadryl", "claritin", "zyrtec", "allegra", "tums", "pepcid",
        "imodium", "miralax", "mucinex", "sudafed")


def med_aliases() -> dict[str, str]:
    """Heard name -> the medication it means, both lower case."""
    from . import vault
    raw = vault.load_config().get(ALIAS_KEY) or {}
    return {str(k).lower(): str(v).lower() for k, v in raw.items()}


def remember_alias(heard: str, real: str) -> None:
    from . import vault
    heard, real = heard.strip().lower(), real.strip().lower()
    if not heard or heard == real:
        return
    cfg = vault.load_config()
    al = dict(cfg.get(ALIAS_KEY) or {})
    al[heard] = real
    cfg[ALIAS_KEY] = al
    vault.save_config(cfg)


def _suggest(name: str) -> str | None:
    from ..domain import med_names
    return med_names.suggest(name)


def _on_file(con, name: str) -> bool:
    low = name.strip().lower()
    real = med_aliases().get(low, low)
    return any(r["substance_name"].strip().lower() in (low, real)
               for r in meds.current_regimens(con))


def med_label(d: dict) -> str:
    out = d.get("name") or ""
    if d.get("amount"):
        out += f" {float(d['amount']):g}" + (f" {d['unit']}" if d.get("unit") else "")
    if d.get("count"):
        out += f" × {d['count']}"
    if d.get("as_needed"):
        out += " (as needed)"
    return out


def guess_kind(name: str) -> str:
    low = name.lower()
    if any(w in low for w in _SUPPLEMENT):
        return "supplement"
    if any(w in low for w in _VITAMIN):
        return "vitamin_mineral"
    if any(w in low for w in _OTC):
        return "otc"
    return "prescription"


def unknown_medications(changes: list[Change]) -> list[dict]:
    """The medications named by doses that could not be imported because the
    PC has no such medication: one row each, with what the phone said about it."""
    found: dict[str, dict] = {}
    for c in changes:
        if c.action != "cannot" or c.entry.get("type") not in ("dose", "medication") \
                or not c.problem.startswith(UNKNOWN_MED):
            continue
        d = c.entry.get("data") or {}
        name = (d.get("name") or "").strip()
        if not name:
            continue
        row = found.setdefault(name.lower(), {
            "name": name, "amount": None, "unit": None, "count": 0, "per_dose": None,
            "as_needed": False, "listed": False, "suggest": _suggest(name),
            "first_date": c.entry.get("date") or "", "kind": guess_kind(name)})
        if c.entry["type"] == "medication":
            row["listed"] = True             # named in a medication list, not a dose
            row["as_needed"] = row["as_needed"] or bool(d.get("as_needed"))
            row["per_dose"] = row["per_dose"] or d.get("count")
        else:
            row["count"] += 1
        if row["name"].islower() and not name.islower():
            row["name"] = name          # "Lisinopril" reads better than "lisinopril"
        if d.get("amount") and row["amount"] is None:
            row["amount"], row["unit"] = d.get("amount"), d.get("unit")
        if c.entry.get("date") and c.entry["date"] < row["first_date"]:
            row["first_date"] = c.entry["date"]
    return sorted(found.values(), key=lambda r: r["name"].lower())


def add_medication(con, name: str, *, heard: str | None = None, kind: str | None = None,
                   amount=None, unit: str | None = None, starts_on: str | None = None,
                   tz_name: str = "America/Chicago", as_needed: bool = True,
                   per_dose: int | None = None) -> int:
    """Put a medication on file with the least the person has to decide: taken
    as needed, from the first day a dose was logged. A schedule can be set
    later under Medications. Returns the regimen id. If the name is already on
    file, nothing new is made and the heard name is just remembered for it."""
    name = " ".join(name.split())
    if not name:
        raise ValueError("the medication needs a name")
    if heard:
        remember_alias(heard, name)
    for r in meds.current_regimens(con):
        if r["substance_name"].strip().lower() == name.lower():
            return int(r["regimen_id"])
    kind = kind or guess_kind(name)
    try:
        amount = float(amount) if amount not in (None, "") else None
    except (TypeError, ValueError):
        amount = None
    if amount is not None and amount <= 0:
        amount = None
    strength = (f"{amount:g} {unit}".strip() if amount else None)
    sid = meds.add_substance(con, name, kind=kind, notes=ADDED_NOTE, strength=strength)
    how = "as needed" if as_needed else "taken regularly; set the times under Medications"
    if per_dose and per_dose > 1:
        how = f"{per_dose} at a time, " + how
    return meds.start_regimen(
        con, sid, dose_amount=amount, dose_unit=(unit or None) if amount else None,
        schedule_kind="prn", tz_name=tz_name,
        starts_on=starts_on or datetime.now().date().isoformat(),
        prn_instructions=how, change_reason=ADDED_NOTE)


def _sleep_times(entry):
    d = entry.get("data") or {}
    wake = datetime.strptime(f"{entry['date']} {entry['time']}", "%Y-%m-%d %H:%M")
    try:
        bed = datetime.strptime(f"{d.get('bed_date')} {d.get('bed_time')}",
                                "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        raise SyncError("the bedtime is not readable") from None
    return bed, wake


def plan(con, payload: dict, source: str = "phone") -> list[Change]:
    """Preview every entry. `source` names where the entries came from
    ("phone", "dictation"): it keys the provenance mapping that makes a
    second import of the same entry a no-op."""
    out = []
    said = _SaidReader(con)
    for entry in payload.get("entries", []):
        if not str(entry.get("id") or ""):
            continue
        if entry.get("type") == SAY:
            out.extend(_plan_said(con, entry, source, said))
            continue
        change = _plan_one(con, entry, source)
        if change is not None:
            out.append(change)
    out.sort(key=lambda c: (c.action == "skip", c.when))
    return out


def _plan_one(con, entry: dict, source: str):
    eid = str(entry.get("id") or "")
    when = f"{entry.get('date', '')} {entry.get('time', '')}".strip()
    try:
        summary = describe(entry)
    except (TypeError, ValueError, AttributeError):
        summary = str(entry.get("type", "entry"))
    if entry.get("type") == "medication":
        # from a spoken medication list: nothing to import as an event; it is
        # put on file from the Add box, or is there already
        d = entry.get("data") or {}
        name = (d.get("name") or "").strip()
        if _on_file(con, name):
            return Change(entry, "skip", summary, when, selected=False,
                          problem="already on your medications")
        return Change(entry, "cannot", summary, when, selected=False,
                      problem=f"{UNKNOWN_MED} {name!r} on the PC yet. "
                              "Add it with the button above")
    prior = _imported(con, eid, source)
    rev = int(entry.get("rev") or 1)
    if entry.get("deleted"):
        if prior and not prior[2]:
            return Change(entry, "delete", summary, when, event_id=prior[0])
        return None                     # never imported, or already gone: nothing to do
    if prior and prior[2]:
        # imported once, then removed on this PC. After "Undo last import" it is
        # offered fresh; after a deletion by hand it is offered but left unticked,
        # so nothing the person removed on purpose slips back in.
        try:
            _check(con, entry)
        except SyncError as exc:
            return Change(entry, "cannot", summary, when, problem=str(exc), selected=False)
        if _removed_by_undo(con, prior[0]):
            return Change(entry, "add", summary, when)
        return Change(entry, "add", summary, when, selected=False,
                      problem="you deleted this here before; tick it to import it again")
    if prior and prior[1] >= rev:
        return Change(entry, "skip", summary, when, event_id=prior[0], selected=False)
    action = "update" if prior else "add"
    try:
        _check(con, entry)
    except SyncError as exc:
        return Change(entry, "cannot", summary, when, problem=str(exc),
                      event_id=prior[0] if prior else None, selected=False)
    return Change(entry, action, summary, when, event_id=prior[0] if prior else None)


# ---------------------------------------------------------------------------
# spoken notes ("Say it" on the phone): free words, read into entries here
# ---------------------------------------------------------------------------
SAY = "say"
REVIEWED_KEY = "phone_said_reviewed"
# per spoken note, the entries offered and left unticked at the last import
DECLINED_KEY = "phone_said_declined"


class _SaidReader:
    """Loads the food matcher once per import, and only if a note needs it."""

    def __init__(self, con):
        self.con = con
        self._index = None

    def read(self, text: str, day: str, time: str, tz: str):
        from datetime import date as _date
        from . import dictation as D
        if self._index is None:
            from . import foodpack as FP
            self._index = FP.FastFoodIndex.load(self.con)
        return D.read(self.con, text, _date.fromisoformat(day), tz, index=self._index,
                      said_at=time)


def _reviewed(con, key: str = REVIEWED_KEY) -> dict:
    row = con.execute("select settings_json from profile where profile_id=1").fetchone()
    try:
        return dict(json.loads(row[0] or "{}").get(key) or {}) if row else {}
    except (ValueError, TypeError, AttributeError):
        return {}


def _mark_reviewed(con, seen: dict, declined: dict | None = None) -> None:
    """Remember which revision of each spoken note the person has looked at, so
    its unread sentences and declined entries are not offered again every time
    the phone sends its whole history."""
    if not seen:
        return
    with tx(con):
        con.execute("insert or ignore into profile (profile_id) values (1)")
        row = con.execute("select settings_json from profile where profile_id=1").fetchone()
        try:
            settings = json.loads(row[0] or "{}")
        except (ValueError, TypeError):
            settings = {}
        done = dict(settings.get(REVIEWED_KEY) or {})
        for k, v in seen.items():
            done[k] = max(int(done.get(k, 0)), int(v))
        settings[REVIEWED_KEY] = done
        left = dict(settings.get(DECLINED_KEY) or {})
        for k in seen:
            left[k] = sorted((declined or {}).get(k, []))
        settings[DECLINED_KEY] = left
        con.execute("update profile set settings_json=? where profile_id=1",
                    (json.dumps(settings),))


def _derived_imports(con, say_id: str, source: str) -> dict[str, int]:
    """Live events already written from one spoken note: derived id -> event id."""
    rows = con.execute(
        """select p.source_ref, p.record_id, e.deleted_at_utc
             from provenance p join health_event e on e.event_id = p.record_id
            where p.record_table='health_event' and p.change_type='origin'
              and p.source_ref like ? order by p.provenance_id""",
        (f"{source}:{say_id}~%",)).fetchall()
    latest: dict[str, tuple] = {}
    for ref, event_id, deleted in rows:
        latest[ref.split(":", 1)[1]] = (int(event_id), deleted)
    return {k: v[0] for k, v in latest.items() if v[1] is None}


def _plan_said(con, entry: dict, source: str, reader: _SaidReader) -> list[Change]:
    say_id = str(entry["id"])
    rev = int(entry.get("rev") or 1)
    text = ((entry.get("data") or {}).get("text") or "").strip()
    when = f"{entry.get('date', '')} {entry.get('time', '')}".strip()
    short = text if len(text) <= 70 else text[:69] + "…"
    alive = _derived_imports(con, say_id, source)

    if entry.get("deleted"):
        return [Change({"id": sub, "type": SAY, "heard": text, "say_id": say_id,
                        "say_rev": rev}, "delete", f"Said: “{short}”", when, event_id=ev)
                for sub, ev in alive.items()]
    try:
        datetime.strptime(when, "%Y-%m-%d %H:%M")
    except ValueError:
        return [Change({**entry, "heard": text}, "cannot", f"Said: “{short}”", when,
                       problem="the date or time is not readable", selected=False)]
    if not text:
        return []
    reviewed = int(_reviewed(con).get(say_id, 0)) >= rev
    declined_map = _reviewed(con, DECLINED_KEY)
    declined = set(declined_map.get(say_id) or [])
    reading = reader.read(text, entry["date"], entry["time"], entry.get("tz") or
                          "America/Chicago")
    out, new_ids = [], set()
    for k, derived in enumerate(reading.entries):
        derived = dict(derived, id=f"{say_id}~{k}", rev=rev, say_id=say_id, say_rev=rev,
                       origin_note="from phone (spoken)")
        new_ids.add(derived["id"])
        change = _plan_one(con, derived, source)
        if change is None:
            continue
        if reviewed and change.action == "add" and change.selected:
            if say_id in declined_map:
                if derived["id"] in declined:
                    continue            # looked at before and left out: stay out
                # not importable then (a medication not on file yet), it is now
            else:
                # reviewed before this was remembered: offer it, but unticked
                change.selected = False
                change.problem = "not imported before; tick it to import it now"
        out.append(change)
    for sub, ev in alive.items():       # the note was edited and says less now
        if sub not in new_ids:
            out.append(Change({"id": sub, "type": SAY, "heard": text, "say_id": say_id,
                               "say_rev": rev}, "delete",
                              f"No longer in what you said: “{short}”", when, event_id=ev))
    if not reviewed:
        for n, u in enumerate(reading.unread):
            out.append(Change({"id": f"{say_id}~u{n}", "type": SAY, "heard": u.heard,
                               "say_id": say_id, "say_rev": rev},
                              "cannot", f"Said: “{u.heard}”", when, problem=u.reason,
                              selected=False))
    return out


# ---------------------------------------------------------------------------
# phone -> PC: apply
# ---------------------------------------------------------------------------
def _food_for(con, item: dict) -> tuple[int, float, str]:
    code = item.get("code")
    qty, unit = float(item["quantity"]), item.get("unit") or "g"
    if code and code.startswith("food:"):
        row = con.execute("select food_id from food where food_id=?",
                          (int(code[5:]),)).fetchone()
        if row:
            return int(row[0]), qty, unit
    elif code:
        row = con.execute("select food_id from food where source_code=? "
                          "order by deleted_at_utc is not null limit 1", (code,)).fetchone()
        if row:
            return int(row[0]), qty, unit
    # a food typed on the phone: kept as the person's own food, per serving
    name = (item.get("name") or "Food from phone").strip()
    kcal = item.get("kcal")
    row = con.execute(
        """select food_id, nutrients_json from food where kind='custom' and lower(name)=?
           and basis_unit='serving' and deleted_at_utc is null order by food_id""",
        (name.lower(),)).fetchall()
    for r in row:
        if _kcal(r["nutrients_json"]) == (None if kcal is None else round(float(kcal), 2)):
            return int(r["food_id"]), qty if unit == "serving" else 1.0, "serving"
    nutrients = {} if kcal is None else {
        "energy_kcal": {"amt": float(kcal), "unit": "kcal", "basis": "label",
                        "ref": "phone"}}
    fid = ns.upsert_food(con, name, kind="custom", basis_amount=1, basis_unit="serving",
                         nutrients=nutrients)
    return fid, qty if unit == "serving" else 1.0, "serving"


def _water_food(con) -> int:
    """The same food the Day screen's water buttons log (see ui.app)."""
    row = con.execute(
        """select food_id from food where lower(name)='water'
           and basis_unit='mL' and deleted_at_utc is null
           order by food_id limit 1""").fetchone()
    if row is not None:
        return int(row[0])
    return ns.upsert_food(con, "Water", kind="custom", basis_unit="mL",
                          nutrients={"fluid_ml": {"amt": 100, "unit": "mL",
                                                  "basis": "db", "ref": "custom"}},
                          servings=[{"label": "glass", "grams": 250}])


def _insert(con, entry: dict) -> list[int]:
    """Write one phone entry; returns its event ids (two for a blood pressure)."""
    out = _insert_one(con, entry)
    return out if isinstance(out, list) else [out]


def _insert_one(con, entry: dict):
    t, d = entry["type"], entry.get("data") or {}
    tz = entry.get("tz") or "America/Chicago"
    stamp = resolve(parse_local(f"{entry['date']} {entry['time']}"), tz)
    note = (d.get("note") or "").strip() or None
    if t == "meal":
        items = []
        for it in d["items"]:
            fid, qty, unit = _food_for(con, it)
            items.append({"food_id": fid, "quantity": qty, "unit": unit})
        return ns.log_meal(con, stamp, tz, items, subtype=d.get("meal") or None,
                           notes=note, source_type="file_import")["event_id"]
    if t == "water":
        return ns.log_meal(con, stamp, tz, [{"food_id": _water_food(con),
                                             "quantity": float(d["ml"]), "unit": "mL"}],
                           subtype="water", source_type="file_import")["event_id"]
    if t == "symptom":
        sev = d.get("severity")
        return records.log_symptom(con, d["name"].strip(), stamp, tz,
                                   severity=None if sev is None else int(round(float(sev))),
                                   notes=note)
    if t == "dose":
        reg = _regimen_for(con, d, entry["date"])
        status = "skipped" if d.get("status") == "skipped" else "taken"
        slot_date = slot_time = None
        if reg["schedule_kind"] == "fixed_times":
            times = [str(x) for x in json.loads(reg["times_local_json"] or "[]")]
            want = next((x for x in times if x[:5] == d.get("slot")), None)
            if want is None and times:
                def mins(hm):
                    return int(hm[:2]) * 60 + int(hm[3:5])
                want = min(times, key=lambda x: abs(mins(x) - mins(entry["time"])))
            slot_date, slot_time = entry["date"], want
            meds.materialize_day(con, entry["date"])
        amount = d.get("amount")
        return meds.log_dose(con, int(reg["regimen_id"]), stamp, tz, status=status,
                             scheduled_date=slot_date, scheduled_time=slot_time,
                             amount_taken=float(amount) if amount else None,
                             unit_taken=d.get("unit") if amount else None,
                             note=entry.get("origin_note") or "from phone")
    if t == "reading":
        analyte, unit = READINGS[d["kind"]]
        unit = d.get("unit") or unit
        if d["kind"] == "bp":
            return [records.add_measurement(con, analyte[0], float(d["value"]), unit,
                                            stamp, tz, kind="vital"),
                    records.add_measurement(con, analyte[1], float(d["value2"]), unit,
                                            stamp, tz, kind="vital")]
        return records.add_measurement(con, analyte, float(d["value"]), unit, stamp, tz,
                                       kind="vital")
    if t == "activity":
        inten = d.get("intensity") if d.get("intensity") in INTENSITIES else None
        return clinical.log_activity(con, d["activity"].strip(), stamp, tz,
                                     minutes=int(round(float(d["minutes"]))),
                                     intensity=inten, source="file_import", notes=note)
    if t == "sleep":
        bed, wake = _sleep_times(entry)
        q = d.get("quality")
        return clinical.log_sleep(con, resolve(bed, tz), stamp, tz,
                                  quality=int(q) if q in (1, 2, 3, 4, 5) else None,
                                  minutes_in_bed=int((wake - bed).total_seconds() // 60),
                                  source="file_import", notes=note)
    if t == "period":
        # one entry per day on Reproductive health; a day already logged on
        # the PC is replaced, with the old values kept in the audit trail
        from datetime import date as _date
        from . import cycle as CY
        if not CY.is_on(con):
            CY.turn_on(con)                 # tracking only; never into reports
        day = _date.fromisoformat(entry["date"])
        CY.log_entry(con, day, tz, flow=d.get("flow"),
                     symptoms=[str(s) for s in (d.get("symptoms") or [])], notes=note)
        return int(CY.entry_on(con, day)["event_id"])
    raise SyncError(f"unknown kind of entry {t!r}")


def _remove(con, event_id: int, reason: str, source: str = "phone") -> None:
    for eid in [event_id] + _also(con, event_id, source):
        alive = con.execute("select deleted_at_utc is null from health_event "
                            "where event_id=?", (eid,)).fetchone()
        if alive and alive[0]:
            corrections.delete_event(con, eid, reason)


def apply(con, changes: list[Change], device: str = "", source: str = "phone",
          origin_note: str = "from phone") -> dict:
    counts = {"added": 0, "updated": 0, "deleted": 0, "failed": 0}
    problems = []
    # one id per import, kept on every entry it writes, so it can be undone whole
    batch = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    counts["batch"] = batch
    for ch in changes:
        if not ch.selected or ch.action in ("skip", "cannot"):
            continue
        entry = ch.entry
        try:
            with tx(con):       # one entry is all or nothing, mapping included
                if ch.action == "delete":
                    _remove(con, ch.event_id, f"deleted on the {source}", source)
                    counts["deleted"] += 1
                    continue
                # the old version goes first, so its rows never mix with the new ones
                if ch.action == "update" and ch.event_id is not None:
                    _remove(con, ch.event_id, f"changed on the {source}", source)
                new_ids = _insert(con, entry)
                con.execute(
                    """insert into provenance (record_table,record_id,field,change_type,
                       source_type,source_ref,value_after_json,actor,note)
                       values ('health_event',?,'*','origin','file_import',?,?,
                               'local_user',?)""",
                    (new_ids[0], f"{source}:{entry['id']}",
                     json.dumps({"rev": int(entry.get("rev") or 1), "device": device,
                                 "also": new_ids[1:], "batch": batch}), origin_note))
            counts["updated" if ch.action == "update" else "added"] += 1
        except Exception as exc:  # one bad entry must not stop the rest
            counts["failed"] += 1
            problems.append(f"{ch.summary}: {exc}")
    # every spoken note shown in this preview has now been reviewed, whatever
    # was ticked: what was left out is not offered again unless the note changes
    seen: dict[str, int] = {}
    declined: dict[str, list[str]] = {}
    for ch in changes:
        sid = ch.entry.get("say_id")
        if sid:
            seen[sid] = max(seen.get(sid, 0), int(ch.entry.get("say_rev") or 1))
            if ch.action == "add" and not ch.selected:
                declined.setdefault(sid, []).append(str(ch.entry.get("id")))
    _mark_reviewed(con, seen, declined)
    counts["problems"] = problems
    return counts


# ---------------------------------------------------------------------------
# undo: take an import back out, so the same file can be imported afresh
# ---------------------------------------------------------------------------
UNDO_REASON = "import undone"


def _removed_by_undo(con, event_id: int) -> bool:
    row = con.execute(
        """select note from provenance where record_table='health_event' and record_id=?
             and change_type='deletion' order by provenance_id desc limit 1""",
        (event_id,)).fetchone()
    return bool(row and row[0] and UNDO_REASON in row[0])


def last_import(con, source: str = "phone") -> dict | None:
    """The most recent import that still has entries on this PC."""
    rows = con.execute(
        """select p.record_id, p.source_ref, p.value_after_json, p.recorded_at_utc,
                  e.deleted_at_utc
             from provenance p join health_event e on e.event_id = p.record_id
            where p.record_table='health_event' and p.change_type='origin'
              and p.source_ref like ? order by p.provenance_id desc""",
        (source + ":%",)).fetchall()
    batches: dict[str, dict] = {}
    order: list[str] = []
    for event_id, ref, after, at, deleted in rows:
        try:
            meta = json.loads(after or "{}")
        except ValueError:
            continue
        b = meta.get("batch")
        if not b:
            # imports made before batches existed: group by the minute they ran
            b = "legacy-" + (at or "")[:16]
        if b not in batches:
            batches[b] = {"batch": b, "at": at, "events": [], "refs": []}
            order.append(b)
        if deleted is None:
            batches[b]["events"].append(int(event_id))
            batches[b]["events"].extend(int(x) for x in meta.get("also", []))
            batches[b]["refs"].append(ref)
    for b in order:                       # newest first
        if batches[b]["events"]:
            return batches[b]
    return None


def undo_import(con, batch: dict, source: str = "phone") -> dict:
    """Soft-delete every entry one import wrote (kept in the audit trail), and
    forget that its spoken notes were reviewed, so importing the same file again
    offers everything fresh."""
    removed = 0
    for event_id in batch["events"]:
        alive = con.execute("select deleted_at_utc is null from health_event "
                            "where event_id=?", (event_id,)).fetchone()
        if alive and alive[0]:
            corrections.delete_event(con, event_id, f"{UNDO_REASON} ({batch['batch']})")
            removed += 1
    said = {ref.split(":", 1)[1].split("~", 1)[0] for ref in batch["refs"] if "~" in ref}
    if said:
        with tx(con):
            row = con.execute("select settings_json from profile where profile_id=1").fetchone()
            settings = json.loads(row[0] or "{}") if row else {}
            done = dict(settings.get(REVIEWED_KEY) or {})
            left = dict(settings.get(DECLINED_KEY) or {})
            for sid in said:
                done.pop(sid, None)
                left.pop(sid, None)
            settings[REVIEWED_KEY] = done
            settings[DECLINED_KEY] = left
            con.execute("update profile set settings_json=? where profile_id=1",
                        (json.dumps(settings),))
    return {"removed": removed, "batch": batch["batch"]}


def import_file(con, path, passphrase: str) -> dict:
    """Non-interactive import of everything importable (the CLI uses this)."""
    payload = read_export(path, passphrase)
    changes = plan(con, payload)
    result = apply(con, changes, device=str(payload.get("device", "")))
    result["skipped"] = sum(c.action == "skip" for c in changes)
    result["cannot"] = [f"{c.summary}: {c.problem}" for c in changes if c.action == "cannot"]
    return result
