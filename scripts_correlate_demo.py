"""A planted association, a confounder, and a false positive — then the charts."""
import os, random, shutil
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from datetime import date, timedelta
from pathlib import Path

from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import records
from health.services import nutrition as ns

random.seed(7)
BASE = Path("/tmp/correlate")
if BASE.exists(): shutil.rmtree(BASE)
BASE.mkdir(parents=True)
DB = BASE / "demo.db"
con = open_db(DB)

def food(name, kcal, sodium=0):
    return ns.upsert_food(con, name, nutrients={
        "energy_kcal": {"amt": kcal, "unit": "kcal", "basis": "db"},
        "sodium_mg": {"amt": sodium, "unit": "mg", "basis": "db"}})

OAT = food("Oatmeal, cooked", 71, 4)
COF = food("Coffee, brewed", 1, 2)
CHE = food("Cheddar cheese", 403, 621)
WAT = food("Water", 0)
TOA = food("Toast, whole wheat", 250, 320)

start = date(2026, 9, 1)
for i in range(70):
    d = (start + timedelta(days=i))
    if i in (11, 12, 13, 40, 41):          # a gap: days with no records at all
        continue
    iso = d.isoformat()
    ate_oat = random.random() < 0.42
    if ate_oat:
        ns.log_meal(con, parse_local(f"{iso} 07:40"), "UTC",
                    [{"food_id": OAT, "quantity": 234, "unit": "g"}], subtype="breakfast")
        ns.log_meal(con, parse_local(f"{iso} 07:45"), "UTC",
                    [{"food_id": COF, "quantity": 237, "unit": "g"}], subtype="breakfast")
        ns.log_meal(con, parse_local(f"{iso} 08:05"), "UTC",
                    [{"food_id": WAT, "quantity": 200, "unit": "g"}], subtype="water")
    else:
        ns.log_meal(con, parse_local(f"{iso} 08:30"), "UTC",
                    [{"food_id": TOA, "quantity": 56, "unit": "g"}], subtype="breakfast")
    ate_cheese = random.random() < 0.32   # cheese shows up on random days
    if ate_cheese:
        ns.log_meal(con, parse_local(f"{iso} 12:20"), "UTC",
                    [{"food_id": CHE, "quantity": 30, "unit": "g"}], subtype="snack")
    ns.log_meal(con, parse_local(f"{iso} 19:00"), "UTC",
                [{"food_id": TOA, "quantity": 84, "unit": "g"}], subtype="dinner")

    # headache: strongly after oatmeal, rarely otherwise
    p_sym = 0.58 if ate_oat else 0.14
    if random.random() < p_sym:
        hour = 13 if ate_oat else 21
        records.log_symptom(con, "Headache", parse_local(f"{iso} {hour:02d}:30"), "UTC",
                            severity=random.choice([4, 5, 6, 7]))
    # bloating: genuinely driven by cheese, independent of oatmeal
    if random.random() < (0.60 if ate_cheese else 0.08):
        records.log_symptom(con, "Bloating", parse_local(f"{iso} 15:10"), "UTC", severity=4)
con.close()

from PySide6.QtWidgets import QApplication
from health.services import vault
from health.ui.app import make_window, open_patterns, shot

vault.save_config({"offsite_path": str(BASE / "offsite")})
app = QApplication.instance() or QApplication([])
win = make_window("light", DB, day=date(2026, 11, 9), backup_directory=BASE / "b",
                  backup_on_close=False, backup_timer=False)
win.show()
view = open_patterns(win)
app.processEvents()
for _ in range(6): app.processEvents()
print("STATUS:", win.status.message.text())
shot(win, str(BASE / "01_patterns_light.png"))

dark = make_window("dark", DB, day=date(2026, 11, 9), backup_directory=BASE / "b",
                   backup_on_close=False, backup_timer=False)
dark.show(); open_patterns(dark)
for _ in range(6): app.processEvents()
shot(dark, str(BASE / "02_patterns_dark.png"))
print("CHARTS:", sorted(p.name for p in (Path("/tmp/personal-health-charts")).glob("*.png")))
print("SHOTS:", sorted(p.name for p in BASE.glob("*.png")))
