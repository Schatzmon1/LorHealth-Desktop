import os, shutil, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.ui.app import make_window, seed_demo, shot

OUT = Path("/tmp/shots5")
if OUT.exists(): shutil.rmtree(OUT)
OUT.mkdir(parents=True)
DB = OUT / "demo.db"
app = QApplication.instance() or QApplication([])
con = open_db(DB); seed_demo(con); con.close()

win = make_window("light", DB, backup_directory=OUT / "backups",
                  backup_on_close=False, backup_tick_ms=100, backup_min_minutes=0)
win.show()
deadline = time.time() + 5
while win.backup_timer.writes == 0 and time.time() < deadline:
    app.processEvents(); QTest.qWait(20)
print("LIGHT writes:", win.backup_timer.writes, "| rail:", win.rail.backup_label.text(),
      "| status:", win.status.message.text())
shot(win, str(OUT / "01_checkpoint_light.png"))

dark = make_window("dark", DB, backup_directory=OUT / "backups",
                   backup_on_close=False, backup_tick_ms=100, backup_min_minutes=0)
dark.show()
deadline = time.time() + 5
while dark.backup_timer.writes == 0 and time.time() < deadline:
    app.processEvents(); QTest.qWait(20)
print("DARK writes:", dark.backup_timer.writes, "| status:", dark.status.message.text())
shot(dark, str(OUT / "02_checkpoint_dark.png"))
print("FILES:", sorted(p.name for p in OUT.glob('*.png')))
