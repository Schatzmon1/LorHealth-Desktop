"""Render the shortcut / backup slice. Headless, deterministic."""
import os, sys, shutil
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path

from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.ui.app import (do_backup, make_window, open_help, open_search,
                           seed_demo, shot, show_quick_add)

OUT = Path("/tmp/shots4")
DB = Path("/tmp/shots4/demo.db")
if OUT.exists():
    shutil.rmtree(OUT)
OUT.mkdir(parents=True)
shutil.rmtree(Path.home() / "PersonalHealth", ignore_errors=True)

app = QApplication.instance() or QApplication([])
con = open_db(DB)
seed_demo(con)
con.close()

# --- light: real backup written by the same function the quit hook calls ---
win = make_window("light", DB, backup_on_close=False)
app.processEvents()
result = do_backup(win, manual=True)
print("BACKUP:", result["message"], "->", result.get("path"))
print("RAIL:", win.rail.backup_label.text())
shot(win, str(OUT / "01_day_light.png"))

pal = open_search(win)
pal.input.setText("oat")
for _ in range(3):
    app.processEvents()
print("PALETTE ROWS:", [r.name.text() for r in pal.rows])
print("PALETTE FOOT:", pal.foot.text())
shot(win, str(OUT / "02_search_palette.png"))
win.close_overlay("search_palette")
app.processEvents()

sheet = open_help(win)
app.processEvents()
shot(win, str(OUT / "03_help.png"))
win.close_overlay("help_sheet")
app.processEvents()

# --- pick a library food from the palette: lands in quick add, unsaved ------
pal = open_search(win)
pal.input.setText("coffee")
for _ in range(3):
    app.processEvents()
target = next(t for t in pal._targets if getattr(t, "kind", "") == "food")
pal._activate(target)
for _ in range(3):
    app.processEvents()
print("QUICKADD PRELOADED:", repr(win.quick_panel.input.text()))
print("QUICKADD SAVE ENABLED:", win.quick_panel.save_btn.isEnabled())
shot(win, str(OUT / "04_quickadd_from_search.png"))
win.close()

# --- dark: status strip after a manual backup ------------------------------
dark = make_window("dark", DB, backup_on_close=False)
app.processEvents()
do_backup(dark, manual=True)
print("DARK STATUS:", dark.status.message.text())
shot(dark, str(OUT / "05_backup_status_dark.png"))

print("\nFILES:", sorted(p.name for p in OUT.glob("*.png")))
