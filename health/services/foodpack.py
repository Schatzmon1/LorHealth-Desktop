"""The bundled food pack: everyday foods and well-known brands, offline.

The pack is a file that ships with the app (built by scripts/build_food_pack.py
from the public USDA FoodData Central downloads). Nothing here goes online:
loading the pack is a local file read followed by ordinary inserts.

Rules the import keeps:
  * a pack food is identified by its source code ("FDC:<id>"), so importing
    again updates rows instead of adding duplicates;
  * a food the user typed in themselves (no source code) is never changed, and
    a pack food with the same name as one of theirs is skipped, so their own
    version stays the only one under that name;
  * a pack food the user deleted stays deleted;
  * a nutrient the source did not state is left out. It never becomes zero.
"""
from __future__ import annotations

import gzip
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from ..db.connection import tx
from ..domain import parser as P

FORMAT = 1
KINDS = ("fdc_sr_legacy", "fdc_foundation", "fdc_branded")
SETTINGS_KEY = "food_pack"
_PACK = Path(__file__).resolve().parent.parent / "data" / "food_pack.json.gz"


def pack_path() -> Path:
    """Where the bundled pack lives (it may not exist in a source checkout)."""
    return _PACK


def read_pack(path=None) -> dict:
    p = Path(path) if path else pack_path()
    opener = gzip.open if p.suffix == ".gz" else open
    with opener(p, "rt", encoding="utf-8") as fh:
        pack = json.load(fh)
    if pack.get("format") != FORMAT:
        raise ValueError(f"food pack format {pack.get('format')!r} is not "
                         f"supported by this build (expected {FORMAT})")
    return pack


def pack_info(path=None) -> dict | None:
    """Header of the pack, or None when no pack file is present."""
    p = Path(path) if path else pack_path()
    if not p.exists():
        return None
    pack = read_pack(p)
    counts = dict.fromkeys(KINDS, 0)
    for row in pack["foods"]:
        counts[KINDS[row[1]]] += 1
    return {"version": pack["version"], "source": pack.get("source"),
            "releases": pack.get("releases", {}), "built": pack.get("built"),
            "foods": len(pack["foods"]), "by_kind": counts, "path": str(p)}


def _pack_name(pack: dict, path) -> str:
    """Packs are tracked by name, so the bundled pack and an extra one the user
    built (for example a larger brand list) are loaded independently."""
    return pack.get("name") or ("bundled" if path is None or Path(path) == pack_path()
                                else Path(path).name.split(".")[0])


def installed(con) -> dict:
    """{pack name: {"version", "foods", ...}} for every pack loaded so far."""
    row = con.execute("select settings_json from profile where profile_id=1").fetchone()
    if row is None:
        return {}
    try:
        return json.loads(row["settings_json"] or "{}").get(SETTINGS_KEY) or {}
    except ValueError:
        return {}


def installed_version(con, name: str = "bundled") -> str | None:
    """Version of the named pack last imported into this database, if any."""
    info = installed(con).get(name)
    return info.get("version") if info else None


def _head_version(p: Path) -> tuple[str | None, str | None]:
    """(name, version) read from the top of the file without loading it all."""
    with (gzip.open if p.suffix == ".gz" else open)(p, "rt", encoding="utf-8") as fh:
        head = fh.read(600)
    name = re.search(r'"name"\s*:\s*"([^"]*)"', head)
    version = re.search(r'"version"\s*:\s*"([^"]*)"', head)
    return (name.group(1) if name else None), (version.group(1) if version else None)


def needs_import(con, path=None) -> bool:
    """True when the pack file is present and is not the one already loaded."""
    p = Path(path) if path else pack_path()
    if not p.exists():
        return False
    name, version = _head_version(p)
    if version is None:
        pack = read_pack(p)
        name, version = pack.get("name"), pack["version"]
    name = name or _pack_name({}, path)
    return version != installed_version(con, name)


def _row_values(row, codes, units, version, built):
    code, kind_i, name, brand, basis, amounts, servings = row
    ref = f"{code}@{version}"
    nutrients = {c: {"amt": amt, "unit": units[c], "basis": "db", "ref": ref}
                 for c, amt in zip(codes, amounts)
                 if amt is not None and c in units}
    serv = [{"label": label, "grams": grams} for label, grams in servings]
    return (KINDS[kind_i], name, brand, code, version, built, 100.0,
            basis or "g", json.dumps(nutrients, separators=(",", ":")),
            json.dumps(serv, separators=(",", ":")))


def import_pack(con, path=None, progress=None) -> int:
    """Load a pack into the food table. Returns how many foods were added or
    updated; importing the same version twice changes nothing and returns 0.

    `progress(done, total)` is called now and then so a window can show a bar.
    """
    pack = read_pack(path)
    name = _pack_name(pack, path)
    version, built = pack["version"], pack.get("built")
    codes = pack["codes"]
    units = {r["nutrient_code"]: r["canonical_unit"] for r in con.execute(
        "select nutrient_code, canonical_unit from nutrient")}
    have = {r["source_code"]: (r["food_id"], r["source_version"])
            for r in con.execute(
                "select food_id, source_code, source_version from food "
                "where source_code is not null")}
    # the user's own foods win: nothing from the pack may share their name
    own = {(r["name"] or "").strip().lower() for r in con.execute(
        "select name from food where source_code is null and deleted_at_utc is null")}

    foods = pack["foods"]
    total = len(foods)
    inserts, updates = [], []
    for i, row in enumerate(foods):
        old = have.get(row[0])
        if old is not None:
            if old[1] != version:
                v = _row_values(row, codes, units, version, built)
                # kind, name, brand, version, retrieved, basis amt/unit, json, json
                updates.append((v[0], v[1], v[2], v[4], v[5], v[6], v[7], v[8], v[9],
                                old[0]))
        elif row[2].strip().lower() not in own:
            inserts.append(_row_values(row, codes, units, version, built))
        if progress and i % 2000 == 0:
            progress(i, total)

    with tx(con):
        if inserts:
            con.executemany(
                """insert into food (kind,name,brand,source_code,source_version,
                   source_retrieved_at,basis_amount,basis_unit,nutrients_json,
                   servings_json) values (?,?,?,?,?,?,?,?,?,?)""", inserts)
        if updates:
            con.executemany(
                """update food set kind=?, name=?, brand=?, source_version=?,
                   source_retrieved_at=?, basis_amount=?, basis_unit=?,
                   nutrients_json=?, servings_json=? where food_id=?""", updates)
        con.execute("insert or ignore into profile (profile_id) values (1)")
        row = con.execute("select settings_json from profile where profile_id=1").fetchone()
        try:
            settings = json.loads(row["settings_json"] or "{}")
        except ValueError:
            settings = {}
        packs = settings.get(SETTINGS_KEY)
        if not isinstance(packs, dict):
            packs = {}
        packs[name] = {"version": version, "foods": total,
                       "source": pack.get("source"),
                       "releases": pack.get("releases", {})}
        settings[SETTINGS_KEY] = packs
        con.execute("update profile set settings_json=? where profile_id=1",
                    (json.dumps(settings),))
    if progress:
        progress(total, total)
    return len(inserts) + len(updates)


def extra_packs(data_dir) -> list[Path]:
    """Extra pack files the user dropped into their data folder
    (food_pack*.json.gz), for example a bigger brand list they built."""
    if not data_dir:
        return []
    return sorted(Path(data_dir).glob("food_pack*.json.gz"))


def ensure_pack(con, data_dir=None, progress=None) -> int:
    """Startup hook: import the bundled pack, and any extra pack in the user's
    data folder, when it is new to this database. A broken extra file is
    skipped; it must never stop the app from opening."""
    changed = 0
    if needs_import(con):
        changed += import_pack(con, progress=progress)
    for p in extra_packs(data_dir):
        try:
            if needs_import(con, p):
                changed += import_pack(con, p, progress=progress)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue
    return changed


# ---------------------------------------------------------------------------
# A food matcher that stays fast with tens of thousands of foods.
#
# parser.FoodIndex scores every food for every query and falls back to a
# character-by-character comparison, which is fine at a few hundred foods and
# takes seconds at forty thousand. This drop-in replacement keeps the same
# scores and the same interface, but looks words up in a table first and only
# runs the slow comparison on foods that share a word start with the query.
# ---------------------------------------------------------------------------
_SPLIT = re.compile(r"[^a-z0-9]+")
#: on equal scores: the user's own foods, then everyday foods, then brands
_KIND_RANK = {"custom": 0, "label": 0, "recipe": 0,
              "fdc_foundation": 1, "fdc_sr_legacy": 1, "fdc_branded": 2}
_MAX_FUZZY = 1500
#: on equal scores a plain form of a food ("Egg, whole, raw, fresh") should come
#: before a processed one ("Egg, yolk, dried"); these words nudge the order
_PLAIN = frozenset({"raw", "fresh", "whole", "plain", "cooked", "brewed"})
_PROCESSED = frozenset({"dried", "powder", "dehydrated", "frozen", "canned", "dry",
                        "substitute", "mix", "concentrate", "imitation", "babyfood",
                        "infant", "instant", "freeze"})


def _stem(token: str) -> str:
    """'eggs' and 'egg' are the same word for matching; so are 'berries'/'berry'."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("es") and token[-3] in "sxzh":
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(text: str) -> list[str]:
    return [_stem(t) for t in _SPLIT.split(text) if t]


#: What most people mean by an everyday word. The reference names are written
#: for dietitians ("Bread, white, commercially prepared, toasted"), so a plain
#: search for "toast" would otherwise put melba toast crackers first. Each
#: entry lists name beginnings, best first; the shortest matching food is used.
#: These only reorder the suggestions. The user still picks, and foods they
#: have logged before always come first.
_WHITE_BREAD = "bread, white, commercially prepared (includes"   # lists a slice
COMMON_PICKS: dict[str, list[str]] = {
    # A slice of toast has the same nutrition as the slice of bread it was;
    # the white toasted entry lists no slice weight, so plain white comes first.
    "toast": [_WHITE_BREAD, "bread, white, commercially prepared, toasted",
              "bread, whole-wheat, commercially prepared, toasted",
              "bread, wheat, toasted", "bread, rye, toasted"],
    "white toast": [_WHITE_BREAD, "bread, white, commercially prepared, toasted"],
    "wheat toast": ["bread, wheat, toasted", "bread, whole-wheat, commercially prepared, toasted"],
    "whole wheat toast": ["bread, whole-wheat, commercially prepared, toasted"],
    "rye toast": ["bread, rye, toasted"],
    "bread": [_WHITE_BREAD, "bread, whole-wheat, commercially prepared",
              "bread, wheat", "bread, rye"],
    "white bread": [_WHITE_BREAD],
    "wheat bread": ["bread, wheat", "bread, whole-wheat, commercially prepared"],
    "whole wheat bread": ["bread, whole-wheat, commercially prepared"],
    "rye bread": ["bread, rye"],
    "half and half": ["cream, fluid, half and half"],
    "oatmeal": ["cereals, oats, regular and quick, unenriched, cooked with water",
                "cereals, oats, regular and quick and instant, unenriched, cooked with water"],
    "oat": ["cereals, oats, regular and quick, unenriched, cooked with water"],
    "rice": ["rice, white, medium-grain, enriched, cooked", "rice, brown, long-grain, cooked",
             "rice, white, short-grain, enriched, cooked"],
    "milk": ["milk, whole, 3.25% milkfat, with added vitamin d",
             "milk, reduced fat, fluid, 2% milkfat, with added vitamin a and vitamin d",
             "milk, lowfat, fluid, 1% milkfat, with added vitamin a and vitamin d",
             "milk, nonfat, fluid, with added vitamin a and vitamin d"],
    "apple": ["apples, raw, with skin", "apples, raw, without skin"],
    "banana": ["bananas, raw"],
    "orange": ["oranges, raw, all commercial varieties", "oranges, raw, navels"],
    "egg": ["egg, whole, cooked, scrambled", "egg, whole, cooked, fried",
            "egg, whole, cooked, hard-boiled", "egg, whole, raw, fresh"],
    "chicken": ["chicken, broilers or fryers, breast, meat only, cooked, roasted",
                "chicken, broilers or fryers, meat only, roasted",
                "chicken, broilers or fryers, breast, meat only, cooked, fried"],
    "chicken breast": ["chicken, broilers or fryers, breast, meat only, cooked, roasted",
                       "chicken, broilers or fryers, breast, meat only, cooked, fried",
                       "chicken breast, oven-roasted, fat-free, sliced"],
    "turkey": ["turkey, retail parts, breast, meat only, cooked, roasted"],
    "salmon": ["fish, salmon, atlantic, farmed, cooked, dry heat",
               "fish, salmon, atlantic, wild, cooked, dry heat"],
    "tuna": ["fish, tuna, light, canned in water, drained solids",
             "fish, tuna, white, canned in water, drained solids"],
    "shrimp": ["crustaceans, shrimp, cooked"],
    "beef": ["beef, ground, unspecified fat content, cooked"],
    "ground beef": ["beef, ground, unspecified fat content, cooked"],
    "bacon": ["pork, cured, bacon, pre-sliced, cooked, pan-fried", "pork, cured, bacon, cooked, baked"],
    "ham": ["ham, sliced, regular"],
    "sausage": ["sausage, italian, pork, cooked"],
    "hot dog": ["frankfurter, meat"],
    "hamburger": ["fast foods, hamburger; single, regular patty; plain",
                  "fast foods, hamburger, large, single patty, with condiments"],
    "cheeseburger": ["fast foods, cheeseburger; single, regular patty; plain"],
    "pizza": ["pizza, cheese topping, regular crust, frozen, cooked",
              "fast food, pizza chain, 14\" pizza, cheese topping, thin crust",
              "fast food, pizza chain, 14\" pizza, cheese topping, thick crust"],
    "fries": ["fast foods, potato, french fried in vegetable oil"],
    "french fries": ["fast foods, potato, french fried in vegetable oil"],
    "pasta": ["pasta, cooked, enriched, with added salt", "pasta, cooked, enriched, without added salt"],
    "spaghetti": ["pasta, cooked, enriched, with added salt"],
    "potato": ["potatoes, baked, flesh, with salt", "potatoes, mashed, home-prepared, whole milk and butter added",
               "potatoes, red, flesh and skin, baked"],
    "mashed potato": ["potatoes, mashed, home-prepared, whole milk and butter added"],
    "sweet potato": ["sweet potato, cooked, baked in skin, flesh, without salt"],
    "butter": ["butter, salted", "butter, without salt"],
    "cheese": ["cheese, cheddar", "cheese, mozzarella, whole milk", "cheese, swiss",
               "cheese, pasteurized process, american, fortified with vitamin d"],
    "cottage cheese": ["cheese, cottage, creamed, large or small curd", "cheese, cottage, lowfat, 2% milkfat"],
    "yogurt": ["yogurt, plain, whole milk", "yogurt, greek, plain, nonfat", "yogurt, fruit, low fat"],
    "ice cream": ["ice creams, vanilla", "ice creams, chocolate"],
    "cream": ["cream, fluid, half and half", "cream, fluid, heavy whipping"],
    "coffee": ["beverages, coffee, brewed, prepared with tap water",
               "beverages, coffee, brewed, prepared with tap water, decaffeinated"],
    "tea": ["beverages, tea, black, brewed, prepared with tap water", "beverages, tea, green, brewed, regular"],
    "water": ["beverages, water, tap, drinking", "water, bottled, generic"],
    "cola": ["beverages, carbonated, cola, regular", "beverages, carbonated, cola, without caffeine"],
    "coke": ["beverages, carbonated, cola, regular"],
    "soda": ["beverages, carbonated, cola, regular", "beverages, carbonated, ginger ale",
             "beverages, carbonated, root beer"],
    "beer": ["alcoholic beverage, beer, regular, all", "alcoholic beverage, beer, light"],
    "wine": ["alcoholic beverage, wine, table, red", "alcoholic beverage, wine, table, white"],
    "orange juice": ["orange juice, chilled, includes from concentrate", "orange juice, raw"],
    "apple juice": ["apple juice, canned or bottled, unsweetened, with added ascorbic acid"],
    "peanut butter": ["peanut butter, smooth style, with salt", "peanut butter, chunk style, with salt"],
    "jam": ["jams and preserves"], "jelly": ["jellies"], "honey": ["honey"],
    "sugar": ["sugars, granulated"], "olive oil": ["oil, olive, salad or cooking"],
    "mayo": ["salad dressing, mayonnaise, regular"], "mayonnaise": ["salad dressing, mayonnaise, regular"],
    "ketchup": ["catsup"], "mustard": ["mustard, prepared, yellow"],
    "lettuce": ["lettuce, iceberg", "lettuce, cos or romaine, raw"],
    "tomato": ["tomatoes, red, ripe, raw, year round average"],
    "onion": ["onions, raw"], "broccoli": ["broccoli, raw", "broccoli, cooked, boiled, drained, without salt"],
    "carrot": ["carrots, raw", "carrots, cooked, boiled, drained, without salt"],
    "spinach": ["spinach, raw", "spinach, cooked, boiled, drained, without salt"],
    "corn": ["corn, sweet, yellow, cooked, boiled, drained, without salt"],
    "peas": ["peas, green, cooked, boiled, drained, without salt"],
    "green beans": ["beans, snap, green, cooked, boiled, drained, without salt"],
    "beans": ["beans, pinto, mature seeds, cooked, boiled, without salt",
              "beans, black, mature seeds, cooked, boiled, without salt"],
    "cucumber": ["cucumber, with peel, raw"], "pepper": ["peppers, sweet, green, raw", "peppers, sweet, red, raw"],
    "mushroom": ["mushrooms, white, raw"], "avocado": ["avocados, raw, all commercial varieties"],
    "strawberry": ["strawberries, raw"], "strawberries": ["strawberries, raw"],
    "blueberry": ["blueberries, raw"], "blueberries": ["blueberries, raw"],
    "grape": ["grapes, red or green"], "watermelon": ["watermelon, raw"], "peach": ["peaches, yellow, raw"],
    "pear": ["pears, raw"], "pineapple": ["pineapple, raw, all varieties"], "mango": ["mangos, raw"],
    "lemon": ["lemons, raw, without peel"],
    "almond": ["nuts, almonds"], "walnut": ["nuts, walnuts, english"],
    "peanut": ["peanuts, all types, dry-roasted, with salt"],
    "chips": ["snacks, potato chips, plain, salted"], "potato chips": ["snacks, potato chips, plain, salted"],
    "popcorn": ["snacks, popcorn, air-popped"], "cracker": ["crackers, saltines"],
    "cookie": ["cookies, chocolate chip, commercially prepared, soft-type"],
    "chocolate": ["candies, milk chocolate", "chocolate, dark, 70-85% cacao solids"],
    "donut": ["doughnuts, cake-type, plain, sugared or glazed"],
    "doughnut": ["doughnuts, cake-type, plain, sugared or glazed"],
    "bagel": ["bagels, plain, enriched, with calcium propionate"],
    "pancake": ["pancakes, plain, prepared from recipe"], "waffle": ["waffles, plain, frozen, ready-to-heat"],
    "tortilla": ["tortillas, ready-to-bake or -fry, flour, refrigerated", "tortillas, ready-to-bake or -fry, corn"],
    "muffin": ["muffins, blueberry, commercially prepared", "english muffins, wheat"],
    "quinoa": ["quinoa, cooked"], "lentils": ["lentils, mature seeds, cooked, boiled, without salt"],
    "tofu": ["tofu, raw, firm", "tofu, fried"],
    "soup": ["soup, chicken noodle, canned, prepared with equal volume water"],
    "chicken soup": ["soup, chicken noodle, canned, prepared with equal volume water"],
    "cereal": ["cereals ready-to-eat, general mills, cheerios", "cereals ready-to-eat, kellogg, kellogg's corn flakes"],
}


#: The portion most people mean when they name a food without an amount.
#: Used only when the chosen food lists a weight for that unit.
DEFAULT_PORTIONS: dict[str, tuple[float, str]] = {
    **{k: (1.0, "cup") for k in (
        "coffee", "tea", "milk", "juice", "orange juice", "apple juice", "water",
        "oatmeal", "oat", "cereal", "rice", "pasta", "spaghetti", "soup",
        "chicken soup")},
    **{k: (1.0, "slice") for k in (
        "toast", "white toast", "wheat toast", "whole wheat toast", "rye toast",
        "bread", "white bread", "wheat bread", "whole wheat bread", "rye bread")},
    **{k: (1.0, "tbsp") for k in (
        "cream", "half and half", "honey", "jam", "jelly", "mayo", "mayonnaise",
        "ketchup", "mustard", "olive oil")},
    "egg": (1.0, "large"), "butter": (1.0, "pat"), "sugar": (1.0, "tsp"),
    "peanut butter": (2.0, "tbsp"), "bagel": (1.0, "bagel"),
    "beer": (1.0, "can"), "cola": (1.0, "can"), "coke": (1.0, "can"),
    "soda": (1.0, "can"), "wine": (1.0, "serving"),
}
#: name words that make a food a drink, so "1 cup" is its natural portion
_DRINK = frozenset({"beverage", "juice", "coffee", "tea", "drink", "lemonade",
                    "smoothie", "nectar"})


def _key_in(q: str, table) -> str | None:
    q = q.strip().lower()
    for k in (q, q[:-1] if q.endswith("s") else q, q[:-2] if q.endswith("es") else q):
        if k in table:
            return k
    return None


def _common_key(q: str) -> str | None:
    return _key_in(q, COMMON_PICKS)


class FastFoodIndex(P.FoodIndex):
    def __init__(self, rows, used=(), last=None):
        super().__init__(rows)
        self._used = set(used)          # foods already logged at least once
        self._last = dict(last or {})   # food_id -> (quantity, unit) logged last time
        self._first: list[str] = []
        self._plain: list[int] = []
        self._names: list[str] = []
        self._tok: list[frozenset] = []
        self._by_token: dict[str, list[int]] = {}
        self._by_prefix: dict[str, list[int]] = {}
        self._by_id: dict[int, int] = {}
        for i, row in enumerate(self.rows):
            name = (row["name"] or "").lower()
            self._names.append(name)
            name_toks = _tokens(name)
            self._first.append(name_toks[0] if name_toks else "")
            self._plain.append(len(_PROCESSED.intersection(name_toks))
                               - len(_PLAIN.intersection(name_toks)))
            toks = frozenset(name_toks + _tokens((row['brand'] or '').lower()))
            self._tok.append(toks)
            self._by_id[row["food_id"]] = i
            for t in toks:
                self._by_token.setdefault(t, []).append(i)
                if len(t) >= 3:
                    self._by_prefix.setdefault(t[:3], []).append(i)

    @classmethod
    def load(cls, con) -> "FastFoodIndex":
        rows = con.execute(
            """select food_id, name, brand, kind, servings_json, basis_unit,
                      source_code, source_version
               from food where deleted_at_utc is null""").fetchall()
        used = [r[0] for r in con.execute(
            "select distinct food_id from meal_item where food_id is not null")]
        last = {}
        for fid, qty, unit in con.execute(
                """select mi.food_id, mi.quantity, mi.unit from meal_item mi
                     join health_event e on e.event_id = mi.event_id
                    where mi.food_id is not null and mi.voided_at_utc is null
                      and e.deleted_at_utc is null
                    order by e.occurred_at_utc, mi.meal_item_id"""):
            last[fid] = (float(qty), unit)          # later rows win
        return cls(rows, used, last)

    def row(self, food_id: int):
        i = self._by_id.get(food_id)
        return None if i is None else self.rows[i]

    def default_portion(self, food_id: int, query: str):
        """What to assume when no amount was typed: the user's own last portion of
        this food, else the everyday portion for the word, else a cup for a drink."""
        last = self._last.get(food_id)
        if last and self.can_measure(food_id, last[1]):
            return last[0], last[1], "same as last time"
        key = _key_in(query, DEFAULT_PORTIONS)
        if key is None and " " in query.strip():
            # "hard boiled egg" is still an egg: try the last word on its own
            key = _key_in(query.strip().split()[-1], DEFAULT_PORTIONS)
        if key:
            qty, unit = DEFAULT_PORTIONS[key]
            if self.can_measure(food_id, unit):
                return qty, unit, ""
        i = self._by_id.get(food_id)
        if i is not None:
            toks = set(self._tok[i])
            if (toks & _DRINK and not toks & _PROCESSED and "alcoholic" not in toks
                    and self.can_measure(food_id, "cup")):
                return 1.0, "cup", ""
        return None

    def _rank(self, i: int, lead: str = ""):
        """Order among equal scores: foods logged before, the user's own foods,
        everyday foods before brands, names that start with the word typed,
        plain forms before processed ones, then the shortest name."""
        row = self.rows[i]
        return (0 if row["food_id"] in self._used else 1,
                _KIND_RANK.get(row["kind"], 1),
                0 if lead and self._first[i] == lead else 1,
                self._plain[i], len(self._names[i]))

    def match(self, query: str, limit: int = 4) -> list[P.Candidate]:
        q = query.strip().lower()
        if not q:
            return []
        q_tokens = _tokens(q)
        scored: dict[int, float] = {}

        if q_tokens:
            # every query word appears in the food's name or brand
            lists = [self._by_token.get(t) for t in q_tokens]
            if all(lists):
                lists.sort(key=len)
                hits = set(lists[0])
                for more in lists[1:]:
                    hits &= set(more)
                    if not hits:
                        break
                for i in hits:
                    scored[i] = P.MATCH_EXACT if self._names[i] == q else P.MATCH_CONTAINS
            # the food's whole name sits inside what was typed ("hot oatmeal")
            q_set = set(q_tokens)
            for t in q_set:
                for i in self._by_token.get(t, ()):
                    if i not in scored and self._names[i] and self._names[i] in q:
                        scored[i] = P.MATCH_CONTAINS

        if len(scored) < limit:
            # typed part of a word, or misspelt it: compare only against foods
            # that share the start of a word with the query
            pool: set[int] = set()
            for t in q_tokens:
                if len(t) >= 3:
                    pool.update(self._by_prefix.get(t[:3], ()))
            pool.difference_update(scored)
            if len(pool) > _MAX_FUZZY:
                pool = set(sorted(pool, key=self._rank)[:_MAX_FUZZY])
            for i in pool:
                name = self._names[i]
                if q in name:
                    scored[i] = P.MATCH_CONTAINS
                    continue
                s = SequenceMatcher(None, q, name).ratio()
                if s >= 0.55:
                    scored[i] = s

        lead = q_tokens[0] if q_tokens else ""
        order = sorted(scored, key=lambda i: (-scored[i], *self._rank(i, lead)))
        picks = self._common(q)
        if picks:
            for i in picks:
                scored.setdefault(i, P.MATCH_CONTAINS)
            # exact names, the user's own foods and foods logged before stay on top;
            # the everyday picks come next, then everything else
            top = [i for i in order if scored[i] >= P.MATCH_EXACT
                   or self.rows[i]["food_id"] in self._used
                   or _KIND_RANK.get(self.rows[i]["kind"], 1) == 0]
            order = top + [i for i in picks if i not in top] + [
                i for i in order if i not in top and i not in picks]
        order = order[:limit]
        return [P.Candidate(self.rows[i]["food_id"], self.rows[i]["name"],
                            self.rows[i]["brand"], scored[i]) for i in order]

    def _common(self, q: str) -> list[int]:
        key = _common_key(q)
        if key is None:
            return []
        cache = self.__dict__.setdefault("_common_cache", {})
        if key not in cache:
            found = []
            for prefix in COMMON_PICKS[key]:
                best = None
                for i, name in enumerate(self._names):
                    if name.startswith(prefix) and self.rows[i]["kind"] != "custom" and (
                            best is None or len(name) < len(self._names[best])):
                        best = i
                if best is not None and best not in found:
                    found.append(best)
            cache[key] = found
        return cache[key]

    def first_serving(self, food_id: int):
        i = self._by_id.get(food_id)
        if i is None:
            return None, None
        servs = json.loads(self.rows[i]["servings_json"] or "[]")
        if servs:
            return servs[0].get("label"), "cup"
        return None, None
