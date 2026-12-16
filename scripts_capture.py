"""Capture the three required renders plus undo and lock proof, honestly."""
import os, shutil, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QPushButton
from health.ui import app as A
from health.db.connection import open_db

OUT = "/tmp/shots3"
shutil.rmtree(OUT, ignore_errors=True); os.makedirs(OUT)
DB = "/tmp/honest.db"
if os.path.exists(DB): os.remove(DB)
con = open_db(DB); A.seed_demo(con); con.close()

app = QApplication([])

# 1 + 2: populated day, light and dark
w = A.make_window("light", DB); A.shot(w, f"{OUT}/01_day_light.png")
w2 = A.make_window("dark", DB); A.shot(w2, f"{OUT}/02_day_dark.png")
print("light meals", w.model.meals_logged, "| lock text:", w.rail.lock_label.text(),
      "| backup:", w.rail.backup_text())

# 3: first run
E = "/tmp/honest_empty.db"
if os.path.exists(E): os.remove(E)
w3 = A.make_window("light", E); A.shot(w3, f"{OUT}/03_day_empty.png")
print("empty meals", w3.model.meals_logged, "| lock text:", w3.rail.lock_label.text())

# 4: undo proof — save a meal, then press Undo for real
w4 = A.make_window("light", DB)
ov, panel = A.show_quick_add(w4, w4.con, w4.day)
for chunk in ("I had oat", "I had oatmeal and", "I had oatmeal and coffee",
              "I had oatmeal and coffee for breakfast"):
    panel.input.setText(chunk); app.processEvents()
panel._save(); app.processEvents()
after_save = w4.model.meals_logged
w4.undo_btn_text = w4.status.undo_btn.text()
A.shot(w4, f"{OUT}/04_after_save_undo_offered.png")
w4.status.undo_btn.click()
for _ in range(3): app.processEvents()
A.shot(w4, f"{OUT}/05_after_undo.png")
print("meals after save:", after_save, "-> after undo:", w4.model.meals_logged,
      "| status:", w4.status.message.text())

# 5: the lock curtain, at expiry
w5 = A.make_window("light", DB, lock_minutes=0)
w5.lock.remaining = 0; w5.lock.lock(); app.processEvents()
A.shot(w5, f"{OUT}/06_locked.png")
print("locked:", w5.lock.locked, "| rail:", w5.rail.lock_label.text())
