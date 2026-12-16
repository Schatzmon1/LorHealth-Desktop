import os, shutil
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from datetime import date
from pathlib import Path
from PySide6.QtWidgets import QApplication
from health.db.connection import open_db
from health.ui.app import make_window, seed_demo, shot, show_quick_add

OUT = Path("/tmp/entry_after")
if OUT.exists(): shutil.rmtree(OUT)
OUT.mkdir(parents=True)
DB = OUT / "demo.db"
app = QApplication.instance() or QApplication([])
con = open_db(DB); seed_demo(con); con.close()
win = make_window("light", DB, day=date(2026, 11, 13), backup_on_close=False,
                  backup_timer=False)
win.show()
ov, panel = show_quick_add(win, win.con, date(2026, 11, 13))
for _ in range(4): app.processEvents()
shot(win, str(OUT / "01_empty.png"))
print("frequent chips:", [b.text() for b in panel.findChildren(type(panel.repeat_btn))][:8])
panel.input.setText("oatmeal and coffee for breakfast")
for _ in range(5): app.processEvents()
shot(win, str(OUT / "02_typed.png"))
print("save enabled:", panel.save_btn.isEnabled(), "| items:", len(panel.proposal.items))

panel._repeat_last()
for _ in range(5): app.processEvents()
panel._repeat_last()
for _ in range(4): app.processEvents()
print("repeat filled:", repr(panel.input.text()[:70]))
shot(win, str(OUT / "03_repeat.png"))
print("SHOTS:", sorted(p.name for p in OUT.glob("*.png")))
