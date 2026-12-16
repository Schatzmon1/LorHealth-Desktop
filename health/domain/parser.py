"""Natural-language meal capture: text in, reviewable proposal out.

Pure domain code — no Qt, no database. The parser never invents a food, never
guesses a portion silently, and reports every assumption it makes so the UI can
show it before anything is saved.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

MEAL_SLOTS = ("breakfast", "lunch", "dinner", "snack", "brunch", "supper")

WORD_NUMBERS = {
    "a": 1.0, "an": 1.0, "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0,
    "five": 5.0, "six": 6.0, "half": 0.5, "quarter": 0.25,
}

UNIT_ALIASES = {
    "cup": "cup", "cups": "cup",
    "g": "g", "gram": "g", "grams": "g",
    "ml": "mL", "milliliter": "mL", "milliliters": "mL", "millilitre": "mL",
    "oz": "oz", "ounce": "oz", "ounces": "oz",
    "slice": "slice", "slices": "slice",
    "tbsp": "tbsp", "tablespoon": "tbsp", "tablespoons": "tbsp",
    "tsp": "tsp", "teaspoon": "tsp", "teaspoons": "tsp",
    "glass": "glass", "glasses": "glass",
    "bowl": "bowl", "bowls": "bowl",
    "serving": "serving", "servings": "serving",
    "piece": "piece", "pieces": "piece",
    "slice_of": "slice",
    "fl oz": "fl oz", "fluid ounce": "fl oz", "fluid ounces": "fl oz",
    "can": "can", "cans": "can",
    "mug": "mug", "mugs": "mug",
}

#: Everyday spellings and shorthands, rewritten before matching (whole words).
SPELLINGS = {"creme": "cream", "crème": "cream", "oj": "orange juice",
             "yoghurt": "yogurt", "expresso": "espresso"}
SPELLING_RE = re.compile(r"\b(" + "|".join(SPELLINGS) + r")\b", re.I)
#: "half and half" is one food, so it must survive the split on "and"
HALF_HALF_RE = re.compile(r"\bhalf\s*(?:and|&|n|-n-|'n')\s*half\b", re.I)
HALF_HALF = "half_and_half"
#: drink containers with no fixed size; taken as one cup, and said so
CUP_LIKE = {"glass": "a glass", "mug": "a mug", "bowl": "a bowl"}

SPLIT_RE = re.compile(r"\s*(?:,|\band\b|\bwith\b|\bplus\b)\s*", re.I)
QTY_RE = re.compile(
    r"^(?P<qty>\d+(?:\.\d+)?|" + "|".join(WORD_NUMBERS) + r")\s*"
    r"(?P<unit>" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) + r")?\b\s*",
    re.I)
TIME_RE = re.compile(r"\b(?:at|around|about)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.I)
SLOT_RE = re.compile(r"\b(?:for|as)\s+(" + "|".join(MEAL_SLOTS) + r")\b", re.I)
SLOT_TAIL_RE = re.compile(r"[\s,]+(" + "|".join(MEAL_SLOTS) + r")\s*$", re.I)
TRAIL_QTY_RE = re.compile(
    r"\s+(?P<qty>\d+(?:\.\d+)?|" + "|".join(WORD_NUMBERS) + r")\s*"
    r"(?P<unit>" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) + r")$",
    re.I)
BARE_QTY_RE = re.compile(r"^(?:\d+(?:\.\d+)?|" + "|".join(WORD_NUMBERS) +
                        r")\s*(?:" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) +
                        r")?$", re.I)
FILLER_RE = re.compile(
    r"^(?:i\s+(?:had|ate|drank|took)|had|ate|drank|some|a\s+bit\s+of|my)\s+", re.I)

MATCH_EXACT, MATCH_CONTAINS, MATCH_FUZZY = 1.0, 0.9, 0.0


@dataclass
class Candidate:
    food_id: int
    name: str
    brand: str | None
    score: float
    serving_label: str | None = None


@dataclass
class ParsedItem:
    text: str
    food_id: int | None = None
    food_name: str | None = None
    brand: str | None = None
    quantity: float | None = None
    unit: str | None = None
    score: float = 0.0
    assumptions: list[str] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    needs_quantity: bool = False
    needs_food: bool = False

    @property
    def resolved(self) -> bool:
        return self.food_id is not None and self.quantity is not None

    @property
    def blocking(self) -> bool:
        return self.needs_food or self.needs_quantity


@dataclass
class Proposal:
    raw: str
    items: list[ParsedItem] = field(default_factory=list)
    subtype: str | None = None
    time_hint: tuple[int, int] | None = None
    slot_assumed: bool = False

    @property
    def blocking(self) -> bool:
        return any(i.blocking for i in self.items)

    @property
    def warnings(self) -> list[str]:
        out = []
        if self.slot_assumed:
            out.append("meal_slot_assumed")
        for item in self.items:
            for a in item.assumptions:
                out.append(a)
        return out

    def to_log_items(self) -> list[dict]:
        return [{"food_id": i.food_id, "quantity": i.quantity, "unit": i.unit}
                for i in self.items if i.resolved]


def _num(token: str) -> float:
    try:
        return float(token)
    except ValueError:
        return WORD_NUMBERS[token.lower()]


class FoodIndex:
    """In-memory matcher over the local catalog. Linear scan is fine at 10k foods."""

    def __init__(self, rows):
        self.rows = list(rows)

    @classmethod
    def load(cls, con) -> "FoodIndex":
        return cls(con.execute(
            """select food_id, name, brand, kind, servings_json, basis_unit,
                      source_code, source_version
               from food where deleted_at_utc is null""").fetchall())

    def _score(self, query: str, row) -> float:
        q = query.strip().lower()
        name = (row["name"] or "").lower()
        brand = (row["brand"] or "").lower()
        if not q:
            return 0.0
        if q == name:
            return MATCH_EXACT
        if q in name or name in q:
            return MATCH_CONTAINS
        # token coverage: "oatmeal cooked" vs "Oatmeal, cooked"
        q_tokens = {t for t in re.split(r"[^a-z0-9]+", q) if t}
        n_tokens = {t for t in re.split(r"[^a-z0-9]+", f"{name} {brand}") if t}
        if q_tokens and q_tokens <= n_tokens:
            return MATCH_CONTAINS
        return SequenceMatcher(None, q, name).ratio()

    def match(self, query: str, limit: int = 4) -> list[Candidate]:
        scored = []
        for row in self.rows:
            s = self._score(query, row)
            if s >= 0.55:
                scored.append(Candidate(row["food_id"], row["name"], row["brand"], s))
        scored.sort(key=lambda c: (-c.score, len(c.name)))
        return scored[:limit]

    def first_serving(self, food_id: int) -> tuple[str | None, str | None]:
        import json
        for row in self.rows:
            if row["food_id"] == food_id:
                servs = json.loads(row["servings_json"] or "[]")
                if servs:
                    return servs[0].get("label"), "cup"
                return None, None
        return None, None

    def row(self, food_id: int):
        for row in self.rows:
            if row["food_id"] == food_id:
                return row
        return None

    def can_measure(self, food_id: int, unit: str | None) -> bool:
        """True when `unit` of this food has a known weight, so it can be saved."""
        from . import nutrition as nut
        row = self.row(food_id)
        if row is None or not unit:
            return False
        if nut.resolve_grams(row, 1.0, unit) is not None:
            return True
        return (nut._get(row, "basis_unit") == "serving"
                and unit.strip().lower() in ("serving", "servings"))

    def default_portion(self, food_id: int, query: str):
        """(quantity, unit, reason) to assume when none was typed, or None to
        fall back to the food's first listed serving."""
        return None


def parse(text: str, index: FoodIndex, *, default_unit: str | None = None) -> Proposal:
    raw = text.strip()
    proposal = Proposal(raw=raw)
    if not raw:
        return proposal

    work = FILLER_RE.sub("", raw).strip()
    work = HALF_HALF_RE.sub(HALF_HALF, work)

    m = TIME_RE.search(work)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        meridiem = (m.group(3) or "").lower()
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            proposal.time_hint = (hour, minute)
        work = TIME_RE.sub(" ", work)

    s = SLOT_RE.search(work)
    if s:
        proposal.subtype = s.group(1).lower()
        work = SLOT_RE.sub(" ", work)
    else:
        t = SLOT_TAIL_RE.search(work)
        if t:
            proposal.subtype = t.group(1).lower()
            work = SLOT_TAIL_RE.sub("", work)
        else:
            proposal.slot_assumed = True

    segments = [seg for seg in SPLIT_RE.split(work) if seg.strip()]
    merged: list[str] = []
    for seg in segments:
        if merged and BARE_QTY_RE.match(seg.strip()) and not BARE_QTY_RE.match(
                merged[-1].strip()):
            merged[-1] = f"{merged[-1]} {seg.strip()}"
        else:
            merged.append(seg)

    for segment in merged:
        segment = FILLER_RE.sub("", segment.strip()).strip(" .")
        if not segment:
            continue
        item = ParsedItem(text=segment)
        qty = None
        unit = None
        qm = QTY_RE.match(segment)
        tm = None if qm else TRAIL_QTY_RE.search(segment)
        if qm:
            qty = _num(qm.group("qty"))
            if qm.group("unit"):
                unit = UNIT_ALIASES[qm.group("unit").lower()]
            segment_query = segment[qm.end():].strip(" .")
        elif tm:
            qty = _num(tm.group("qty"))
            unit = UNIT_ALIASES[tm.group("unit").lower()]
            segment_query = segment[:tm.start()].strip(" .")
        else:
            segment_query = segment
        # "a cup of coffee": the "of" belongs to the amount, not the food
        segment_query = re.sub(r"^of\s+", "", segment_query, flags=re.I)
        segment_query = segment_query.replace(HALF_HALF, "half and half")
        item.text = segment_query or segment
        lookup = SPELLING_RE.sub(lambda m: SPELLINGS[m.group(1).lower()], segment_query)

        cands = index.match(lookup)
        item.candidates = cands
        if not cands:
            item.needs_food = True
            # keep what was said about the amount, so a later match keeps it too
            item.quantity, item.unit = qty, unit
            proposal.items.append(item)
            continue

        best = cands[0]
        item.food_id = best.food_id
        item.food_name = best.name
        item.brand = best.brand
        item.score = best.score
        ambiguous = (len(cands) > 1 and cands[1].score >= 0.9
                     and cands[0].score <= 0.91)

        portion = index.default_portion(best.food_id, lookup)
        if qty is None:
            if portion:
                qty, unit, why = portion
            else:
                label, fallback = index.first_serving(best.food_id)
                qty, why = 1.0, ""
                unit = label or fallback or (default_unit or "serving")
            item.assumptions.append(
                f"quantity not stated for “{segment_query}” — assumed {qty:g} {unit}"
                + (f" ({why})" if why else ""))
        elif unit is None:
            if portion:
                unit = portion[1]
            else:
                label, fallback = index.first_serving(best.food_id)
                unit = label or fallback
            if unit is None:
                item.needs_quantity = True
                item.assumptions.append(
                    f"“{segment_query}” needs a unit; none is known for this food")
                proposal.items.append(item)
                continue
            # a number with no unit ("one hard boiled egg"): say which unit was used
            item.assumptions.append(
                f"no unit said for “{segment_query}” — assumed {qty:g} {unit}")
        elif (unit in CUP_LIKE and not index.can_measure(best.food_id, unit)
              and index.can_measure(best.food_id, "cup")):
            item.assumptions.append(f"{CUP_LIKE[unit]} of “{segment_query}” taken "
                                    f"as 1 cup (8 fl oz); change it if yours is bigger")
            unit = "cup"
        if not index.can_measure(best.food_id, unit):
            # saving would fail: no weight is known for this unit of this food
            item.quantity, item.unit = qty, unit
            item.needs_quantity = True
            item.assumptions.append(
                f"no weight is known for a {unit} of {best.name}; choose another unit")
            proposal.items.append(item)
            continue
        item.quantity, item.unit = qty, unit
        if ambiguous:
            item.assumptions.append(
                f"“{segment_query}” matched {len(cands)} foods; using {best.name}")
        proposal.items.append(item)
    return proposal
