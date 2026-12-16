"""Write mobile/foods.json from the bundled food pack, for the phone app.

The phone needs names, calories and portion weights to offer the same foods
as the desktop; the full nutrient vectors stay on the PC, where a meal from
the phone is matched back to the same food by its code (for example SR28:01123)
and frozen with every nutrient the pack lists.

    python scripts/build_mobile_foods.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from health.services.foodpack import COMMON_PICKS, read_pack  # noqa: E402


def build(out: Path) -> dict:
    pack = read_pack()
    codes = pack["codes"]
    k = codes.index("energy_kcal")
    foods = []
    for code, _kind, name, brand, basis, amounts, servings in pack["foods"]:
        kcal = amounts[k] if k < len(amounts) else None
        foods.append([code, name if not brand else f"{name} ({brand})",
                      None if kcal is None else round(kcal, 1), basis or "g",
                      [[lab, round(g, 1)] for lab, g in servings]])
    data = {"version": pack["version"], "source": pack["source"],
            "foods": foods, "common": COMMON_PICKS}
    out.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False),
                   encoding="utf-8")
    return {"foods": len(foods), "bytes": out.stat().st_size}


if __name__ == "__main__":
    print(build(ROOT / "mobile" / "foods.json"))
