"""The offline food pack: building it, loading it, and matching against it."""
from __future__ import annotations

import csv
import gzip
import importlib.util
import json
from pathlib import Path

import pytest

from health.db.connection import open_db
from health.domain import parser as P
from health.domain.timeutil import parse_local
from health.services import foodpack as FP
from health.services import nutrition as ns

ROOT = Path(__file__).resolve().parent.parent
CODES = ["energy_kcal", "protein_g", "carb_g", "fat_g", "sat_fat_g", "fiber_g",
         "sugar_g", "added_sugar_g", "sodium_mg", "cholesterol_mg", "calcium_mg",
         "potassium_mg", "phosphorus_mg", "magnesium_mg"]


def _amounts(**kw):
    return [kw.get(c) for c in CODES]


def _pack(tmp_path, version="v1", name=None, foods=None, filename="pack.json.gz"):
    foods = foods if foods is not None else [
        ["SR28:09040", 0, "Bananas, raw", None, "g",
         _amounts(energy_kcal=89.0, protein_g=1.09, potassium_mg=358.0, sodium_mg=1.0),
         [["cup", 225.0], ["cup, sliced", 150.0]]],
        ["SR28:01123", 0, "Egg, whole, raw, fresh", None, "g",
         _amounts(energy_kcal=143.0, protein_g=12.6), [["large", 50.0]]],
        ["SR28:01124", 0, "Egg, yolk, dried", None, "g",
         _amounts(energy_kcal=669.0), []],
        ["FDC:111", 2, "Honey Nut Cheerios", "General Mills", "g",
         _amounts(energy_kcal=375.0, sodium_mg=571.0), [["serving", 37.0]]],
        ["FDC:112", 2, "Cola", "Coca-Cola", "mL",
         _amounts(energy_kcal=42.0, sugar_g=10.6), [["serving", 355.0]]],
    ]
    pack = {"format": 1, "version": version, "source": "test", "built": "2026-11-14",
            "releases": {}, "codes": CODES, "foods": foods}
    if name:
        pack["name"] = name
    path = tmp_path / filename
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        json.dump(pack, fh)
    return path


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "t.db")
    yield c
    c.close()


def _food(con, code):
    return con.execute("select * from food where source_code=?", (code,)).fetchone()


# -- loading ------------------------------------------------------------------
def test_import_adds_foods_with_units_and_source(con, tmp_path):
    path = _pack(tmp_path)
    assert FP.import_pack(con, path) == 5
    banana = _food(con, "SR28:09040")
    assert banana["kind"] == "fdc_sr_legacy" and banana["source_version"] == "v1"
    nutrients = json.loads(banana["nutrients_json"])
    assert nutrients["energy_kcal"] == {"amt": 89.0, "unit": "kcal", "basis": "db",
                                        "ref": "SR28:09040@v1"}
    assert nutrients["potassium_mg"]["unit"] == "mg"
    assert json.loads(banana["servings_json"])[0] == {"label": "cup", "grams": 225.0}
    cola = _food(con, "FDC:112")
    assert cola["kind"] == "fdc_branded" and cola["basis_unit"] == "mL"
    assert cola["brand"] == "Coca-Cola"


def test_a_nutrient_the_source_did_not_state_is_absent_not_zero(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    nutrients = json.loads(_food(con, "SR28:01123")["nutrients_json"])
    assert set(nutrients) == {"energy_kcal", "protein_g"}


def test_importing_the_same_pack_twice_changes_nothing(con, tmp_path):
    path = _pack(tmp_path)
    FP.import_pack(con, path)
    before = con.execute("select count(*), max(updated_at_utc) from food").fetchone()
    assert FP.import_pack(con, path) == 0
    after = con.execute("select count(*), max(updated_at_utc) from food").fetchone()
    assert tuple(before) == tuple(after)
    assert FP.needs_import(con, path) is False


def test_a_newer_pack_updates_rows_in_place(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    food_id = _food(con, "SR28:09040")["food_id"]
    con.execute("update food set is_favorite=1 where food_id=?", (food_id,))
    newer = _pack(tmp_path, version="v2", foods=[
        ["SR28:09040", 0, "Bananas, raw", None, "g", _amounts(energy_kcal=90.0), []]])
    assert FP.needs_import(con, newer) is True
    assert FP.import_pack(con, newer) == 1
    row = _food(con, "SR28:09040")
    assert row["food_id"] == food_id and row["is_favorite"] == 1
    assert json.loads(row["nutrients_json"])["energy_kcal"]["amt"] == 90.0
    assert con.execute("select count(*) from food").fetchone()[0] == 5
    assert FP.installed_version(con, "pack") == "v2"


def test_the_users_own_food_is_never_touched_or_shadowed(con, tmp_path):
    mine = ns.upsert_food(con, "bananas, RAW", nutrients={
        "energy_kcal": {"amt": 1, "unit": "kcal", "basis": "db"}})
    assert FP.import_pack(con, _pack(tmp_path)) == 4
    assert _food(con, "SR28:09040") is None
    row = con.execute("select * from food where food_id=?", (mine,)).fetchone()
    assert json.loads(row["nutrients_json"])["energy_kcal"]["amt"] == 1
    assert row["source_code"] is None


def test_a_pack_food_the_user_deleted_stays_deleted(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    con.execute("update food set deleted_at_utc='2026-11-14T00:00:00Z' "
                "where source_code='FDC:111'")
    FP.import_pack(con, _pack(tmp_path, version="v2"))
    assert _food(con, "FDC:111")["deleted_at_utc"] is not None


def test_logged_meals_keep_their_numbers_when_the_pack_changes(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    fid = _food(con, "SR28:09040")["food_id"]
    ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                [{"food_id": fid, "quantity": 100, "unit": "g"}], subtype="breakfast")
    FP.import_pack(con, _pack(tmp_path, version="v2", foods=[
        ["SR28:09040", 0, "Bananas, raw", None, "g", _amounts(energy_kcal=500.0), []]]))
    kept = json.loads(con.execute("select nutrients_json from meal_item").fetchone()[0])
    assert kept["energy_kcal"]["amt"] == pytest.approx(89.0)


def test_version_is_recorded_without_a_profile_row_and_keeps_other_settings(con, tmp_path):
    assert FP.installed(con) == {} and FP.installed_version(con) is None
    FP.import_pack(con, _pack(tmp_path, name="bundled"))
    assert FP.installed_version(con) == "v1"
    con.execute("""update profile set settings_json=json_set(settings_json,
                   '$.theme', 'dark') where profile_id=1""")
    FP.import_pack(con, _pack(tmp_path, version="v2", name="bundled"))
    settings = json.loads(con.execute(
        "select settings_json from profile where profile_id=1").fetchone()[0])
    assert settings["theme"] == "dark"
    assert settings["food_pack"]["bundled"]["version"] == "v2"
    # the sensitive-module default must survive the row being created here
    from health.services import modules as MOD
    assert MOD.enabled(con, "womens_health") is False


def test_extra_pack_in_the_data_folder_loads_beside_the_bundled_one(con, tmp_path, monkeypatch):
    bundled = _pack(tmp_path, name="bundled", filename="bundled.json.gz")
    monkeypatch.setattr(FP, "_PACK", bundled)
    data = tmp_path / "data"
    data.mkdir()
    _pack(data, name="brands", filename="food_pack_brands.json.gz", foods=[
        ["FDC:999", 2, "Oreo Cookies", "Nabisco", "g", _amounts(energy_kcal=480.0), []]])
    (data / "food_pack_broken.json.gz").write_bytes(b"not a gzip file")
    assert FP.ensure_pack(con, data) == 6
    assert _food(con, "FDC:999")["brand"] == "Nabisco"
    assert set(FP.installed(con)) == {"bundled", "brands"}
    assert FP.ensure_pack(con, data) == 0


def test_an_unknown_pack_format_is_refused(con, tmp_path):
    path = tmp_path / "old.json.gz"
    with gzip.open(path, "wt") as fh:
        json.dump({"format": 99, "version": "x", "codes": [], "foods": []}, fh)
    with pytest.raises(ValueError):
        FP.import_pack(con, path)


def test_no_pack_file_means_nothing_to_do(con, tmp_path, monkeypatch):
    monkeypatch.setattr(FP, "_PACK", tmp_path / "absent.json.gz")
    assert FP.pack_info() is None
    assert FP.needs_import(con) is False and FP.ensure_pack(con) == 0


# -- matching -------------------------------------------------------------------
def test_fast_index_finds_plurals_brands_and_typos(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    idx = FP.FastFoodIndex.load(con)
    assert idx.match("eggs")[0].name == "Egg, whole, raw, fresh"      # plain form first
    assert idx.match("banana")[0].name == "Bananas, raw"
    assert idx.match("bananna")[0].name == "Bananas, raw"             # misspelt
    assert idx.match("cheerios")[0].name == "Honey Nut Cheerios"
    assert idx.match("general mills")[0].name == "Honey Nut Cheerios"  # by brand
    assert idx.match("zzzz") == []
    assert idx.first_serving(idx.match("banana")[0].food_id)[0] == "cup"


def test_fast_index_puts_the_users_own_and_logged_foods_first(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    mine = ns.upsert_food(con, "Egg sandwich, mine", nutrients={
        "energy_kcal": {"amt": 250, "unit": "kcal", "basis": "db"}})
    assert FP.FastFoodIndex.load(con).match("egg")[0].food_id == mine
    yolk = _food(con, "SR28:01124")["food_id"]
    ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                [{"food_id": yolk, "quantity": 10, "unit": "g"}], subtype="breakfast")
    assert FP.FastFoodIndex.load(con).match("egg")[0].food_id == yolk


def test_fast_index_works_with_the_parser(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    prop = P.parse("2 eggs and a banana for breakfast", FP.FastFoodIndex.load(con))
    assert [(i.food_name, i.quantity) for i in prop.items] == [
        ("Egg, whole, raw, fresh", 2.0), ("Bananas, raw", 1.0)]


def test_fast_index_agrees_with_the_plain_index_on_exact_names(con, tmp_path):
    FP.import_pack(con, _pack(tmp_path))
    slow, fast = P.FoodIndex.load(con), FP.FastFoodIndex.load(con)
    for name in ("Bananas, raw", "honey nut cheerios", "Cola"):
        assert fast.match(name)[0].food_id == slow.match(name)[0].food_id
        assert fast.match(name)[0].score == P.MATCH_EXACT


# -- the bundled pack ---------------------------------------------------------------
def test_bundled_pack_loads_and_has_sane_values(con):
    info = FP.pack_info()
    if info is None:
        pytest.skip("no bundled pack in this checkout")
    assert info["foods"] > 5000
    assert FP.import_pack(con) == info["foods"]
    assert FP.installed_version(con) == info["version"]
    banana = con.execute("select * from food where name='Bananas, raw'").fetchone()
    n = json.loads(banana["nutrients_json"])
    assert n["energy_kcal"]["amt"] == 89 and n["potassium_mg"]["amt"] == 358
    assert FP.import_pack(con) == 0
    # every stored unit is the nutrient's canonical unit, so day totals add up
    canon = {r[0]: r[1] for r in con.execute(
        "select nutrient_code, canonical_unit from nutrient")}
    for row in con.execute("select nutrients_json from food limit 500"):
        for code, v in json.loads(row[0]).items():
            assert v["unit"] == canon[code] and v["amt"] is not None


# -- the builder ------------------------------------------------------------------
def _builder():
    spec = importlib.util.spec_from_file_location(
        "build_food_pack", ROOT / "scripts" / "build_food_pack.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def test_builder_reads_fdc_csv_and_keeps_only_known_brands(tmp_path, con):
    B = _builder()
    d = tmp_path / "fdc"
    d.mkdir()
    _csv(d / "food.csv", ["fdc_id", "data_type", "description", "food_category_id",
                          "publication_date"],
         [[1, "sr_legacy_food", "Bananas, raw", 9, "2019-04-01"],
          [2, "foundation_food", "Milk, whole", 1, "2023-04-01"],
          [3, "sample_food", "ignored sample", 1, "2023-04-01"],
          [10, "branded_food", "HONEY NUT CHEERIOS", "", "2022-01-01"],
          [11, "branded_food", "HONEY NUT CHEERIOS", "", "2024-01-01"],
          [12, "branded_food", "MYSTERY SNACK", "", "2024-01-01"],
          [13, "branded_food", "COLA", "", "2024-01-01"],
          [14, "branded_food", "OLD COOKIE", "", "2020-01-01"]])
    _csv(d / "food_nutrient.csv", ["id", "fdc_id", "nutrient_id", "amount"],
         [[1, 1, 1008, 89], [2, 1, 1092, 358], [3, 1, 1051, 74.9],
          [4, 2, 2047, 61], [5, 2, 2048, 60], [6, 2, 1003, 3.27],
          [7, 3, 1008, 1], [8, 10, 1008, 370], [9, 11, 1008, 375],
          [10, 11, 1093, 571], [11, 11, 1235, 32.1], [12, 12, 1008, 500],
          [13, 13, 1008, 42], [14, 14, 1008, 480]])
    _csv(d / "measure_unit.csv", ["id", "name"], [[1000, "cup"], [9999, "undetermined"]])
    _csv(d / "food_portion.csv", ["id", "fdc_id", "seq_num", "amount", "measure_unit_id",
                                  "portion_description", "modifier", "gram_weight"],
         [[1, 1, 1, 1, 9999, "", "cup, mashed", 225],
          [2, 1, 2, 1, 9999, "", "cup, sliced", 150],
          [3, 2, 1, 2, 1000, "", "", 488]])
    _csv(d / "branded_food.csv",
         ["fdc_id", "brand_owner", "brand_name", "serving_size", "serving_size_unit",
          "household_serving_fulltext", "modified_date", "available_date",
          "market_country", "discontinued_date"],
         [[10, "GENERAL MILLS SALES INC.", "CHEERIOS", 28, "g", "0.75 cup", "", "2022-01-01", "United States", ""],
          [11, "GENERAL MILLS SALES INC.", "CHEERIOS", 37, "g", "1 cup", "", "2024-01-01", "United States", ""],
          [12, "Nobody Foods LLC", "MYSTERY", 30, "g", "", "", "2024-01-01", "United States", ""],
          [13, "The Coca-Cola Company", "COCA-COLA", 355, "ml", "1 can", "", "2024-01-01", "United States", ""],
          [14, "Mondelez", "OREO", 30, "g", "", "", "2020-01-01", "United States", "2021-01-01"]])
    out = tmp_path / "food_pack_test.json.gz"
    pack = B.build([d], out, log=lambda *_a: None)
    by_code = {r[0]: r for r in pack["foods"]}
    assert set(by_code) == {"FDC:1", "FDC:2", "FDC:11", "FDC:13"}
    assert pack["name"] == "food_pack_test" and pack["codes"] == CODES
    banana = dict(zip(CODES, by_code["FDC:1"][5]))
    assert banana["energy_kcal"] == 89 and banana["potassium_mg"] == 358
    assert banana["sodium_mg"] is None                  # not stated, so not zero
    assert by_code["FDC:1"][6] == [["cup", 225.0], ["cup, sliced", 150.0]]
    assert dict(zip(CODES, by_code["FDC:2"][5]))["energy_kcal"] == 61   # 2047 before 2048
    assert by_code["FDC:2"][6] == [["cup", 244.0]]
    cheerios = by_code["FDC:11"]                         # newest duplicate kept
    assert cheerios[1:4] == [2, "Honey Nut Cheerios", "Cheerios"]
    assert cheerios[6] == [["serving", 37.0], ["cup", 37.0]]
    assert by_code["FDC:13"][4] == "mL" and by_code["FDC:13"][3] == "Coca-Cola"
    # and the loader accepts what the builder wrote
    assert FP.import_pack(con, out) == 4
    assert FP.installed_version(con, "food_pack_test") == pack["version"]


def test_builder_reads_standard_reference_ascii(tmp_path):
    B = _builder()
    d = tmp_path / "sr"
    d.mkdir()
    abbrev = ["~09040~", "~BANANAS,RAW~", "74.91", "89", "1.09", "0.33", "0.82", "22.84",
              "2.6", "12.23", "5", "0.26", "27", "22", "358", "1"] + [""] * 28 + \
             ["0.112", "0.032", "0.073", "0", "225", "~1 cup, mashed~", "37.5",
              "~.25 cup~", "36"]
    assert len(abbrev) == 53
    (d / "ABBREV.txt").write_text("^".join(abbrev) + "\r\n", encoding="latin-1")
    (d / "FOOD_DES.txt").write_text(
        "~09040~^~0900~^~Bananas, raw~^~BANANAS,RAW~^~~^~~^~Y~^~Skin~^36^~~^6.25^3.36^8.37^3.60\r\n",
        encoding="latin-1")
    pack = B.build([d], tmp_path / "food_pack.json.gz", log=lambda *_a: None)
    row = pack["foods"][0]
    assert row[:5] == ["SR28:09040", 0, "Bananas, raw", None, "g"] and pack["name"] == "bundled"
    got = dict(zip(CODES, row[5]))
    assert got["energy_kcal"] == 89 and got["sat_fat_g"] == 0.112
    assert got["cholesterol_mg"] == 0 and got["added_sugar_g"] is None
    # the second weight is the same unit at the same weight, so it is dropped
    assert row[6] == [["cup", 225.0]]


def test_builder_helpers():
    B = _builder()
    assert B.title_case("M&M'S PEANUT BUTTER AND JELLY") == "M&M's Peanut Butter and Jelly"
    assert B.title_case("Bananas, raw") == "Bananas, raw"
    assert B.serving_from_text("2 tbsp", 32) == ("tbsp", "tbsp", 16.0)
    assert B.serving_from_text("1 1/2 cup (40 g)", 60) == ("cup", "cup (40 g)", 40.0)
    assert B.serving_from_text(".75 cup", 30) == ("cup", "cup", 40.0)
    assert B.serving_from_text("", 30) is None and B.serving_from_text("cup", 0) is None
    known = B._brand_matcher()
    assert known("KELLOGG COMPANY US") and known("The Coca-Cola Company")
    assert not known("Marsupial Farms")           # 'mars' must match as a whole word
