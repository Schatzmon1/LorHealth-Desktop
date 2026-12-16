"""Build the offline food pack that ships with the app.

    python scripts/build_food_pack.py <folder> [<folder> ...] [--out FILE]

Each folder holds USDA files you have already downloaded and unzipped. This
script never goes online. Two layouts are understood, and folders can be mixed:

  * FoodData Central CSV downloads (https://fdc.nal.usda.gov/download-datasets):
    the unzipped "SR Legacy", "Foundation Foods" and/or "Branded Foods" CSV
    folders (each contains food.csv, food_nutrient.csv, ...).
  * USDA Standard Reference ASCII files: a folder with ABBREV.txt and
    FOOD_DES.txt (release 28 layout).

Everyday foods are all kept. Branded foods are cut down to well-known brand
owners (see BRAND_OWNERS), de-duplicated, and capped, so the pack stays small.
Values are per 100 g (or per 100 mL for branded liquids). A nutrient the source
does not state is left out of the pack; it is never written as zero.

Output: health/data/food_pack.json.gz, read by health/services/foodpack.py.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import sys
from datetime import date
from pathlib import Path

FORMAT = 1
KINDS = ("fdc_sr_legacy", "fdc_foundation", "fdc_branded")
# the app's nutrient codes, in the order amounts are stored in the pack
CODES = ["energy_kcal", "protein_g", "carb_g", "fat_g", "sat_fat_g", "fiber_g",
         "sugar_g", "added_sugar_g", "sodium_mg", "cholesterol_mg", "calcium_mg",
         "potassium_mg", "phosphorus_mg", "magnesium_mg"]
# FoodData Central nutrient ids -> app code. Where two ids mean the same thing
# the first one listed wins (1008 is kcal; 2047/2048 are the Atwater energies
# Foundation Foods use when 1008 is absent).
FDC_NUTRIENTS = {
    1008: "energy_kcal", 2047: "energy_kcal", 2048: "energy_kcal",
    1003: "protein_g", 1005: "carb_g", 1004: "fat_g", 1258: "sat_fat_g",
    1079: "fiber_g", 2000: "sugar_g", 1063: "sugar_g", 1235: "added_sugar_g",
    1093: "sodium_mg", 1253: "cholesterol_mg", 1087: "calcium_mg",
    1092: "potassium_mg", 1091: "phosphorus_mg", 1090: "magnesium_mg",
}
FDC_PRIORITY = {1008: 0, 2047: 1, 2048: 2, 2000: 0, 1063: 1}
# column positions in the SR ABBREV.txt file (release 28 documentation, p. 44)
SR_ABBREV = {"energy_kcal": 3, "protein_g": 4, "fat_g": 5, "carb_g": 7, "fiber_g": 8,
             "sugar_g": 9, "calcium_mg": 10, "magnesium_mg": 12, "phosphorus_mg": 13,
             "potassium_mg": 14, "sodium_mg": 15, "sat_fat_g": 44,
             "cholesterol_mg": 47}

# Well-known US brand owners. Matched as whole words inside the brand owner or
# brand name, ignoring case and punctuation.
BRAND_OWNERS = """
general mills|kellogg|kelloggs|post consumer brands|post foods|quaker|pepsico|frito lay
|coca cola|dr pepper|keurig dr pepper|nestle|kraft heinz|kraft|heinz|mondelez|nabisco
|campbell|campbells|pepperidge farm|conagra|hormel|tyson|smucker|jm smucker|hershey
|mars|mars wrigley|unilever|danone|dannon|chobani|yoplait|fage|stonyfield|oikos|siggi
|land o lakes|tillamook|sargento|kerrygold|organic valley|horizon organic|fairlife
|silk|oatly|almond breeze|blue diamond|planters|skippy|jif|peter pan|nutella|ferrero
|barilla|ragu|prego|classico|rao|de cecco|ronzoni|mueller|buitoni|bertolli
|del monte|dole|chiquita|green giant|birds eye|bird s eye|libby|bush|bushs|goya
|progresso|amy s kitchen|amys|annie s|annies|kashi|bear naked|nature valley|kind
|clif|larabar|rxbar|quest nutrition|quest|premier protein|ensure|boost|glucerna
|gatorade|powerade|bodyarmor|vitaminwater|la croix|lacroix|polar|canada dry|sprite
|pepsi|mountain dew|fanta|7up|a w|snapple|arizona|lipton|pure leaf|gold peak
|tropicana|minute maid|simply orange|simply|ocean spray|welch|welchs|mott|motts|v8
|starbucks|folgers|maxwell house|dunkin|nescafe|keurig|green mountain|swiss miss
|oscar mayer|hillshire farm|jimmy dean|johnsonville|ball park|hebrew national|applegate
|butterball|perdue|foster farms|boar s head|boars head|spam|bumble bee|starkist
|chicken of the sea|wild planet|gorton|gortons|sea pak|seapak
|stouffer|stouffers|lean cuisine|healthy choice|marie callender|banquet|hungry man
|smart ones|digiorno|red baron|tombstone|totino|totinos|hot pockets|el monte|ore ida
|eggo|pillsbury|betty crocker|duncan hines|bisquick|king arthur|gold medal|bob s red mill
|bobs red mill|arrowhead mills|domino|c h|splenda|truvia|karo|mccormick|lawry|lawrys
|old bay|hidden valley|wish bone|ken s|kens|newman s own|newmans own|hellmann|hellmanns
|best foods|miracle whip|french s|frenchs|grey poupon|gulden|a 1|sweet baby ray
|kikkoman|la choy|tabasco|frank s redhot|cholula|huy fong|old el paso|ortega|taco bell
|mission|la banderita|guerrero|tostitos|doritos|lay s|lays|ruffles|cheetos|fritos
|pringles|cape cod|kettle|utz|snyder|snyders|rold gold|wise|popchips|smartfood
|orville redenbacher|pop secret|act ii|skinny pop|skinnypop|boom chicka pop
|ritz|triscuit|wheat thins|cheez it|goldfish|club|town house|saltine|premium|keebler
|oreo|chips ahoy|nilla|fig newtons|nutter butter|famous amos|pepperidge|milano
|little debbie|hostess|entenmann|entenmanns|sara lee|thomas|arnold|oroweat
|nature s own|natures own|wonder|dave s killer bread|daves killer bread|king s hawaiian
|kings hawaiian|martin s|martins|ezekiel|food for life|udi|udis|schar
|ben jerry|ben and jerry|haagen dazs|breyers|edy|edys|dreyer|blue bell|talenti|halo top
|klondike|popsicle|good humor|drumstick|magnum|cool whip|reddi wip|jell o|jello
|snack pack|kozy shack|philadelphia|velveeta|cracker barrel|babybel|laughing cow
|kraft singles|borden|daisy|breakstone|knudsen|egg beaters|eggland s best|egglands best
|reese|reeses|snickers|m m|m ms|twix|milky way|kit kat|butterfinger|skittles
|starburst|haribo|trolli|jolly rancher|twizzlers|ghirardelli|lindt|dove|godiva
|russell stover|tootsie|werther|altoids|trident|orbit|extra
|cheerios|chex|wheaties|lucky charms|cinnamon toast crunch|special k|frosted flakes
|raisin bran|rice krispies|froot loops|corn flakes|grape nuts|honey bunches|shredded wheat
|cream of wheat|malt o meal|mccann|bob evans|idahoan|uncle ben|ben s original
|bens original|minute rice|mahatma|rice a roni|zatarain|zatarains|near east|knorr
|swanson|pacific foods|imagine|kitchen basics|college inn|better than bouillon
|muir glen|hunt|hunts|contadina|rotel|ro tel|red gold|s w|eden foods
|laura scudder|smuckers|welch s|bonne maman|polaner|justin|justins|maranatha
|trader joe|kirkland|great value|365|market pantry|good gather|simple truth|kroger
|signature select|o organics|private selection|member s mark|members mark|aldi
|wegmans|publix|h e b|heb|meijer|whole foods
"""


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split())


def _brand_matcher():
    names = sorted({_norm(b) for b in BRAND_OWNERS.replace("\n", "").split("|") if b.strip()},
                   key=len, reverse=True)
    pattern = re.compile(r"(?:^| )(" + "|".join(re.escape(n) for n in names) + r")(?: |$)")
    return lambda text: bool(pattern.search(_norm(text)))


_SMALL = {"and", "or", "of", "the", "in", "with", "a", "an", "for", "to", "on", "n"}


def title_case(text: str) -> str:
    """Branded descriptions arrive in capitals; make them readable."""
    text = " ".join((text or "").split())
    if not text or text != text.upper():
        return text
    out = []
    for i, word in enumerate(text.lower().split(" ")):
        if i and word in _SMALL:
            out.append(word)
        else:
            out.append(re.sub(r"(^|[\-/&(\"])([a-z])",
                              lambda m: m.group(1) + m.group(2).upper(), word))
    return " ".join(out)


def _f(text):
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def _round(x: float) -> float:
    return round(x, 3) if abs(x) < 10 else round(x, 1)


def _amounts(by_code: dict) -> list:
    return [(_round(by_code[c]) if by_code.get(c) is not None else None) for c in CODES]


_LEAD = re.compile(r"^\s*(\d+\s+\d+/\d+|\d*\.?\d+(?:\s*/\s*\d+)?)\s+(.*)$")


def _count(text: str) -> float | None:
    text = text.strip()
    try:
        if " " in text and "/" in text:
            whole, frac = text.split(None, 1)
            a, b = frac.split("/")
            return float(whole) + float(a) / float(b)
        if "/" in text:
            a, b = text.split("/")
            return float(a) / float(b)
        return float(text)
    except (ValueError, ZeroDivisionError):
        return None


def serving_from_text(desc: str, grams: float):
    """'1 cup, mashed' weighing 225 g -> ('cup', 'cup, mashed', 225.0).
    '2 tbsp' weighing 32 g -> ('tbsp', 'tbsp', 16.0). Returns None if unusable."""
    desc = " ".join((desc or "").split()).strip(" ,")
    if not desc or not grams or grams <= 0:
        return None
    n = 1.0
    m = _LEAD.match(desc)
    if m:
        got = _count(m.group(1))
        if got and got > 0:
            n, desc = got, m.group(2).strip(" ,")
    if not desc:
        return None
    full = desc[:40]
    short = desc.split(",")[0].split("(")[0].strip()[:24] or full
    return short, full, round(grams / n, 2)


def add_servings(found: list, limit: int = 4) -> list:
    """De-duplicate labels: the first use of 'cup' keeps the short label, a
    second, different 'cup' keeps its full text ('cup, sliced')."""
    out, seen = [], set()
    for item in found:
        if item is None:
            continue
        short, full, grams = item
        label = short if short.lower() not in seen else full
        if label.lower() in seen:
            continue
        seen.add(label.lower())
        out.append([label, grams])
        if len(out) >= limit:
            break
    return out


# -- USDA Standard Reference ASCII (ABBREV.txt + FOOD_DES.txt) -----------------
def _sr_fields(line: str) -> list[str]:
    return [f.strip("~") for f in line.rstrip("\r\n").split("^")]


def read_sr_ascii(folder: Path, release: str) -> list:
    names, brands = {}, {}
    with open(folder / "FOOD_DES.txt", encoding="latin-1") as fh:
        for line in fh:
            f = _sr_fields(line)
            if len(f) > 5:
                names[f[0]] = f[2]
                brands[f[0]] = f[5] or None
    foods = []
    with open(folder / "ABBREV.txt", encoding="latin-1") as fh:
        for line in fh:
            f = _sr_fields(line)
            if len(f) < 53 or f[0] not in names:
                continue
            by_code = {code: _f(f[i]) for code, i in SR_ABBREV.items()}
            servings = add_servings([serving_from_text(f[49], _f(f[48]) or 0),
                                     serving_from_text(f[51], _f(f[50]) or 0)])
            foods.append([f"SR{release}:{f[0]}", 0, names[f[0]], brands[f[0]], "g",
                          _amounts(by_code), servings])
    return foods


# -- FoodData Central CSV -----------------------------------------------------------
def _rows(path: Path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        yield from csv.DictReader(fh)


def read_fdc_csv(folder: Path, *, brand_cap: int, per_owner_cap: int, log=print) -> list:
    wanted_types = {"sr_legacy_food": 0, "foundation_food": 1, "branded_food": 2}
    foods: dict[str, list] = {}           # fdc_id -> pack row
    for r in _rows(folder / "food.csv"):
        k = wanted_types.get(r.get("data_type"))
        if k is not None:
            foods[r["fdc_id"]] = [f"FDC:{r['fdc_id']}", k, r["description"].strip(),
                                  None, "g", None, []]
    branded_file = folder / "branded_food.csv"
    serving: dict[str, list] = {}
    if branded_file.exists():
        is_known = _brand_matcher()
        best: dict[tuple, tuple] = {}     # (name, brand) -> (date, fdc_id)
        meta: dict[str, dict] = {}
        for r in _rows(branded_file):
            fid = r["fdc_id"]
            if fid not in foods or foods[fid][1] != 2:
                continue
            if (r.get("discontinued_date") or "").strip():
                continue
            country = (r.get("market_country") or "United States").strip()
            if country and country != "United States":
                continue
            owner, brand = r.get("brand_owner") or "", r.get("brand_name") or ""
            if not (is_known(owner) or is_known(brand)):
                continue
            shown = title_case(brand.strip() or owner.strip()) or None
            key = (_norm(foods[fid][2]), _norm(shown or ""))
            stamp = (r.get("available_date") or r.get("modified_date") or "", int(fid))
            if key not in best or stamp > best[key][0]:
                best[key] = (stamp, fid)
            meta[fid] = {"brand": shown, "owner": _norm(owner) or _norm(brand),
                         "size": _f(r.get("serving_size")),
                         "unit": (r.get("serving_size_unit") or "").strip().lower(),
                         "household": r.get("household_serving_fulltext") or ""}
        keep = sorted(best.values(), reverse=True)        # newest first
        per_owner: dict[str, int] = {}
        chosen = set()
        for _stamp, fid in keep:
            owner = meta[fid]["owner"]
            if per_owner.get(owner, 0) >= per_owner_cap or len(chosen) >= brand_cap:
                continue
            per_owner[owner] = per_owner.get(owner, 0) + 1
            chosen.add(fid)
        for fid in [f for f, row in foods.items() if row[1] == 2 and f not in chosen]:
            del foods[fid]
        for fid in chosen:
            m = meta[fid]
            row = foods[fid]
            row[2] = title_case(row[2])
            row[3] = m["brand"]
            liquid = m["unit"] in ("ml", "mlt")
            row[4] = "mL" if liquid else "g"
            if m["size"] and m["unit"] in ("g", "grm", "ml", "mlt"):
                serving[fid] = [("serving", "serving", m["size"]),
                                serving_from_text(m["household"], m["size"])]
        log(f"  branded: kept {len(chosen):,} of {len(meta):,} from known brands")
    else:
        for fid in [f for f, row in foods.items() if row[1] == 2]:
            del foods[fid]

    # nutrients: the big file, streamed once
    values: dict[str, dict] = {}
    rank: dict[tuple, int] = {}
    for r in _rows(folder / "food_nutrient.csv"):
        fid = r["fdc_id"]
        if fid not in foods:
            continue
        try:
            nid = int(float(r["nutrient_id"]))
        except (TypeError, ValueError):
            continue
        code = FDC_NUTRIENTS.get(nid)
        amount = _f(r.get("amount"))
        if code is None or amount is None:
            continue
        pr = FDC_PRIORITY.get(nid, 0)
        if (fid, code) in rank and rank[(fid, code)] <= pr:
            continue
        rank[(fid, code)] = pr
        values.setdefault(fid, {})[code] = amount

    # household portions for the everyday foods
    portions = folder / "food_portion.csv"
    if portions.exists():
        units = {}
        if (folder / "measure_unit.csv").exists():
            units = {r["id"]: r["name"] for r in _rows(folder / "measure_unit.csv")}
        for r in _rows(portions):
            fid = r["fdc_id"]
            if fid not in foods or foods[fid][1] == 2:
                continue
            grams, amount = _f(r.get("gram_weight")), _f(r.get("amount")) or 1.0
            unit = units.get(r.get("measure_unit_id"), "")
            if unit.lower() in ("undetermined", ""):
                unit = ""
            text = " ".join(x for x in (unit, (r.get("modifier") or "").strip(),
                                        (r.get("portion_description") or "").strip())
                            if x) or "serving"
            serving.setdefault(fid, []).append(
                serving_from_text(f"{amount:g} {text}", grams or 0))

    out = []
    for fid, row in foods.items():
        if not values.get(fid):
            continue                       # nothing the app tracks: not useful
        row[5] = _amounts(values[fid])
        row[6] = add_servings(serving.get(fid, []))
        out.append(row)
    return out


def build(folders, out: Path, *, brand_cap=30000, per_owner_cap=600,
          sr_release="28", name=None, log=print) -> dict:
    foods, releases = [], {}
    for folder in map(Path, folders):
        if (folder / "ABBREV.txt").exists() and (folder / "FOOD_DES.txt").exists():
            got = read_sr_ascii(folder, sr_release)
            releases[folder.name] = f"USDA Standard Reference release {sr_release}"
        elif (folder / "food.csv").exists():
            got = read_fdc_csv(folder, brand_cap=brand_cap,
                               per_owner_cap=per_owner_cap, log=log)
            releases[folder.name] = "FoodData Central CSV"
        else:
            raise SystemExit(f"{folder}: no food.csv and no ABBREV.txt/FOOD_DES.txt here")
        log(f"{folder}: {len(got):,} foods")
        foods.extend(got)

    # one row per source id; an everyday food and a brand may share a name
    seen, unique = set(), []
    for row in foods:
        if row[0] in seen or not row[2]:
            continue
        seen.add(row[0])
        unique.append(row)
    unique.sort(key=lambda r: (r[1], r[2].lower()))
    pack = {"format": FORMAT,
            "name": name or ("bundled" if out.name == "food_pack.json.gz"
                             else out.name.split(".")[0]),
            "version": f"{date.today().isoformat()}-{len(unique)}",
            "source": "U.S. Department of Agriculture, Agricultural Research Service "
                      "(public domain)",
            "built": date.today().isoformat(), "releases": releases,
            "codes": CODES, "foods": unique}
    out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out, "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump(pack, fh, separators=(",", ":"), ensure_ascii=False)
    counts = {k: sum(1 for r in unique if r[1] == i) for i, k in enumerate(KINDS)}
    log(f"wrote {out} · {len(unique):,} foods {counts} · "
        f"{out.stat().st_size / 1e6:.1f} MB")
    return pack


def main(argv=None) -> int:
    here = Path(__file__).resolve().parent.parent
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("folders", nargs="+", help="unzipped USDA download folder(s)")
    p.add_argument("--out", default=str(here / "health" / "data" / "food_pack.json.gz"))
    p.add_argument("--brand-cap", type=int, default=30000,
                   help="most branded foods to keep (default 30000)")
    p.add_argument("--per-owner-cap", type=int, default=600,
                   help="most foods to keep from one brand owner (default 600)")
    p.add_argument("--sr-release", default="28")
    p.add_argument("--name", help="pack name; packs with different names are "
                                  "loaded side by side (default: from the file name)")
    args = p.parse_args(argv)
    build(args.folders, Path(args.out), brand_cap=args.brand_cap,
          per_owner_cap=args.per_owner_cap, sr_release=args.sr_release,
          name=args.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
