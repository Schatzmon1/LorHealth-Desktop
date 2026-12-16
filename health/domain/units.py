"""Unit conversion with an explicit registry.

Rule: convert VALUES, never reference ranges. A reference range belongs to the
laboratory that produced it and is stored in that lab's units verbatim.
"""
from __future__ import annotations

MASS = {"g": 1.0, "mg": 1e-3, "mcg": 1e-6, "kg": 1e3, "lb": 453.59237, "oz": 28.349523125}
VOLUME = {"mL": 1.0, "L": 1000.0, "tsp": 4.92892159375, "tbsp": 14.78676478125,
          "cup": 236.5882365, "fl_oz": 29.5735295625}
ENERGY = {"kcal": 1.0, "kJ": 0.239005736, "cal": 0.001}
FAMILIES = {"mass": MASS, "volume": VOLUME, "energy": ENERGY}
REGISTRY: dict[str, float] = {}
for _t in FAMILIES.values():
    REGISTRY.update(_t)


class UnitError(ValueError):
    pass


def dimension(unit: str) -> str | None:
    for name, table in FAMILIES.items():
        if unit in table:
            return name
    return None


def convert(value: float, src: str, dst: str) -> float:
    if src == dst:
        return float(value)
    ds, dd = dimension(src), dimension(dst)
    if ds is None or dd is None:
        raise UnitError(f"unknown unit: {src if ds is None else dst}")
    if ds != dd:
        raise UnitError(f"cannot convert {src} to {dst} ({ds} vs {dd})")
    table = FAMILIES[ds]
    return float(value) * table[src] / table[dst]


def is_compatible(a: str, b: str) -> bool:
    return a == b or (dimension(a) is not None and dimension(a) == dimension(b))
