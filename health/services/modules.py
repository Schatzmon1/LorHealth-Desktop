"""Module toggles: what a report may include unless the user opts in.

The spec asks for two separate things and they are not the same control:
  * a module can be switched off entirely (§5.10), and
  * sensitive categories stay out of reports unless explicitly selected (§6.5).

So `enabled()` gates the UI and `reportable()` gates the document. A module can
be on for daily use and still excluded from a report handed to a clinician.
"""
from __future__ import annotations

import json

from ..db.connection import tx

#: sensitive by default, per §4.1 safe defaults. Off means off.
DEFAULT_MODULES = {"womens_health": False}
#: modules that never appear in a report unless the user selects them, even
#: when the module itself is enabled
SENSITIVE = {"womens_health", "reproductive"}
MODULE_LABEL = {"womens_health": "Reproductive health"}
#: not sensitive, but off unless ticked: exploratory statistics do not belong
#: in a clinician handoff by default
OFF_BY_DEFAULT = {"associations"}
SELECTABLE = [("medications", "Medications", "regimens, doses and dose status"),
              ("labs", "Laboratory results", "values with their reported ranges"),
              ("symptoms", "Symptoms", "episodes, severity and location"),
              ("clinical_history", "Medical & surgical history", "conditions, procedures"),
              ("activity", "Activity", "sessions and recorded minutes"),
              ("sleep", "Sleep", "nights, asleep vs in bed"),
              ("nutrition", "Nutrition", "daily intake against targets"),
              ("associations", "Association analysis", "exploratory, not clinical"),
              ("womens_health", "Reproductive health", "periods and cycle symptoms, only if you tick it")]


def settings(con) -> dict:
    row = con.execute("select modules_json from profile where profile_id=1").fetchone()
    if row is None:
        return dict(DEFAULT_MODULES)
    try:
        data = json.loads(row["modules_json"] or "{}")
    except ValueError:
        data = {}
    merged = dict(DEFAULT_MODULES)
    merged.update({k: bool(v) for k, v in data.items()})
    return merged


def set_module(con, name: str, on: bool) -> None:
    data = settings(con)
    if name in SENSITIVE and on:
        # enabling a sensitive module also opts it into its own report; the
        # user just said yes, asking twice would be theatre
        data[name] = True
        data[f"{name}_in_reports"] = True
    else:
        data[name] = bool(on)
        if name in SENSITIVE and not on:
            data[f"{name}_in_reports"] = False
    _save(con, data)


def set_in_reports(con, name: str, on: bool) -> None:
    data = settings(con)
    if name in SENSITIVE and on and not data.get(name):
        raise ValueError(f"{name} must be enabled before it can be reported")
    data[f"{name}_in_reports"] = bool(on)
    _save(con, data)


def _save(con, data: dict) -> None:
    with tx(con):
        con.execute("insert or ignore into profile (profile_id) values (1)")
        con.execute("update profile set modules_json=? where profile_id=1",
                    (json.dumps(data),))


def enabled(con, name: str) -> bool:
    if name in SENSITIVE:
        return bool(settings(con).get(name))
    return True          # non-sensitive modules are always on in this build


def reportable(con, name: str) -> bool:
    """Whether a section may appear in an exported report."""
    data = settings(con)
    if name in SENSITIVE:
        # both switches must be on: an enabled module is not consent to print it
        return bool(data.get(name)) and bool(data.get(f"{name}_in_reports"))
    return bool(data.get(f"{name}_in_reports", name not in OFF_BY_DEFAULT))


def selection(con) -> dict[str, bool]:
    return {name: reportable(con, name) for name, _l, _d in SELECTABLE}


def apply_selection(con, chosen: dict[str, bool]) -> None:
    for name, on in chosen.items():
        if name in SENSITIVE:
            if on:
                set_module(con, name, True)
            else:
                data = settings(con)
                data[f"{name}_in_reports"] = False
                _save(con, data)
        else:
            data = settings(con)
            data[f"{name}_in_reports"] = bool(on)
            _save(con, data)
