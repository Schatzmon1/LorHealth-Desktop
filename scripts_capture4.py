import os, shutil, subprocess
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from PySide6.QtWidgets import QApplication
from health.db.connection import open_db
from health.services import vault
from health.ui.app import do_offsite, make_window, open_search, seed_demo, shot

BASE = Path("/tmp/shots6"); MOUNT = Path("/tmp/shots6/volume")
if BASE.exists(): shutil.rmtree(BASE)
BASE.mkdir(parents=True); MOUNT.mkdir(parents=True)
DB = BASE / "demo.db"
subprocess.run(["sudo", "-n", "mount", "-t", "tmpfs", "-o", "size=48m", "tmpfs", str(MOUNT)], check=True)
app = QApplication.instance() or QApplication([])
try:
    con = open_db(DB); seed_demo(con); con.close()
    vault.save_config({"offsite_path": str(MOUNT)})
    win = make_window("light", DB, backup_directory=BASE / "local", backup_on_close=False, backup_timer=False)
    app.processEvents()
    r = do_offsite(win)
    print("VERDICT:", r.get("verdict"), "| STATUS:", win.status.message.text(), "| RAIL:", win.rail.offsite_label.text())
    shot(win, str(BASE / "01_offsite_light.png"))

    pal = open_search(win); app.processEvents()
    print("COMMANDS:", [row.name.text() for row in pal.rows])
    shot(win, str(BASE / "02_palette_offsite.png"))
    win.close_overlay("search_palette"); app.processEvents()

    same = BASE / "same_disk_folder"; same.mkdir()
    vault.save_config({"offsite_path": str(same)})
    dark = make_window("dark", DB, backup_directory=BASE / "local", backup_on_close=False, backup_timer=False)
    app.processEvents()
    r2 = do_offsite(dark)
    print("SAME-DISK:", r2.get("verdict"), "| STATUS:", dark.status.message.text(), "| RAIL:", dark.rail.offsite_label.text())
    shot(dark, str(BASE / "03_same_disk_dark.png"))
finally:
    subprocess.run(["sudo", "-n", "umount", str(MOUNT)], capture_output=True)
print("SHOTS:", sorted(p.name for p in BASE.glob("*.png")))
