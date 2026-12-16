"""Nutrition snapshotting: freeze the nutrient vector at logging time.

Spec principle 4.1.6 (preserve history) fails silently if meal totals are joined
live to a mutable catalog: shipping a new food database, or correcting a custom
food, would rewrite every past day. Every logged item therefore carries its own
copy of the values it was scored with.
"""
from __future__ import annotations

import json

from .units import MASS, VOLUME, convert


class SnapshotError(ValueError):
    pass


class IncompleteQuantity(SnapshotError):
    """The portion cannot be expressed in grams without inventing a density."""


def _get(row, key, default=None):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


def servings(food) -> list[dict]:
    return json.loads(_get(food, "servings_json") or "[]")


#: serving labels in the food list that are plain volumes ("fl oz" there, "fl_oz" here)
_VOLUME_LABELS = {"fl oz": "fl_oz", "fl_oz": "fl_oz", "fluid ounce": "fl_oz",
                  "cup": "cup", "tbsp": "tbsp", "tsp": "tsp", "ml": "mL", "l": "L"}


def _volume(unit: str) -> str | None:
    return _VOLUME_LABELS.get(str(unit).strip().lower())


def resolve_grams(food, quantity: float, unit: str) -> float | None:
    if unit in MASS:
        return convert(quantity, unit, "g")
    if unit in VOLUME and _get(food, "basis_unit") == "mL":
        return convert(quantity, unit, "mL")
    for s in servings(food):
        if str(s.get("label", "")).strip().lower() == unit.strip().lower():
            if s.get("grams"):
                return quantity * float(s["grams"])
    # A cup of coffee when the food lists only "fl oz": convert between volumes
    # using the food's own weight for one of them. No density is invented.
    want = _volume(unit)
    if want:
        for s in servings(food):
            have = _volume(s.get("label", ""))
            if have and s.get("grams"):
                return (quantity * convert(1.0, want, "mL") / convert(1.0, have, "mL")
                        * float(s["grams"]))
    if unit in ("serving", "servings") and servings(food):
        grams = servings(food)[0].get("grams")
        if grams:
            return quantity * float(grams)
    return None


def servings_count(food, quantity: float, unit: str, grams: float | None) -> float | None:
    """How many servings a portion is, for a food whose values are per serving."""
    if unit.strip().lower() in ("serving", "servings"):
        return float(quantity)
    serv = servings(food)
    weight = serv[0].get("grams") if serv else None
    if grams is not None and weight:
        return grams / float(weight)
    return None


def snapshot(food, quantity: float, unit: str) -> tuple[dict, float | None]:
    """Return (frozen nutrient vector, grams).

    Raises IncompleteQuantity rather than guessing a serving weight. A nutrient
    the source lists without an amount is frozen as amount NULL: "not stated"
    must never become 0 in a total.
    """
    if quantity <= 0:
        raise SnapshotError("quantity must be greater than zero")
    nutrients = json.loads(_get(food, "nutrients_json") or "{}")
    basis_unit = _get(food, "basis_unit")
    basis_amount = float(_get(food, "basis_amount") or 100)
    grams = resolve_grams(food, quantity, unit)
    n_servings = (servings_count(food, quantity, unit, grams)
                  if basis_unit == "serving" else None)
    out: dict[str, dict] = {}
    for code, value in nutrients.items():
        raw = value.get("amt")
        if basis_unit == "serving":
            if n_servings is None:
                raise IncompleteQuantity(
                    f"cannot scale {code!r}: this food's values are per serving and "
                    f"{quantity} {unit} has no known serving weight. Enter the portion "
                    f"in servings, or add a serving weight.")
            scaled = None if raw is None else float(raw) * n_servings / basis_amount
        elif grams is None:
            raise IncompleteQuantity(
                f"cannot scale {code!r}: {quantity} {unit} has no known weight. "
                f"Add a serving weight for {unit!r}, or enter the portion in grams."
            )
        else:
            scaled = None if raw is None else float(raw) * grams / basis_amount
        out[code] = {
            "amt": None if scaled is None else round(scaled, 4),
            "unit": value.get("unit"),
            "basis": value.get("basis", "db"),
            "ref": value.get("ref"),
        }
    return out, grams
