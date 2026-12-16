"""Timeline at scale: 100k events, virtualised, with measured paint cost."""
import os, shutil, statistics, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.ui import timeline as U
from health.ui.theme import LIGHT, DARK

BASE = Path("/tmp/timeline")
if BASE.exists(): shutil.rmtree(BASE)
BASE.mkdir(parents=True)
DB = BASE / "big.db"
con = open_db(DB)

N = 100_000
start = date(2024, 1, 1)
t0 = time.time()
con.execute("begin")
rows = []
for i in range(N):
    d = (start + timedelta(days=i // 40)).isoformat()
    hh, mm = 6 + (i % 15), (i * 7) % 60
    local = f"{hh:02d}:{mm:02d}:00"
    utc = f"{d}T{hh:02d}:{mm:02d}:00.000Z"
    etype = ["meal", "meal", "dose", "meal", "symptom", "meal", "measurement",
             "meal", "note", "meal"][i % 10]
    rows.append((etype, None, utc, d, local, "UTC", 0, "user_entered", "confirmed"))
con.executemany("""insert into health_event
    (event_type, event_subtype, occurred_at_utc, local_date, local_time, tz_name,
     tz_offset_minutes, source_type, verification_status)
    values (?,?,?,?,?,?,?,?,?)""", rows)
con.commit()
print(f"inserted {N:,} events in {time.time()-t0:.1f}s")

t0 = time.time()
from health.services import timeline as TL
total = TL.count(con)
print(f"count query: {total:,} in {time.time()-t0:.2f}s")

app = QApplication.instance() or QApplication([])

def measure(theme, width=728, height=640):
    model = U.TimelineModel(theme)
    t0 = time.time()
    data, stats = TL.load(con)
    load_s = time.time() - t0
    model.set_rows(data)
    view = U.TimelineList(theme, model)
    view.resize(width, height)
    view.show()
    for _ in range(3): app.processEvents()
    view.itemDelegate().paints = 0
    view.viewport().repaint()
    app.processEvents()
    painted = view.itemDelegate().paints

    # scroll 60 steps, time each frame
    times = []
    for step in range(60):
        t0 = time.time()
        view.verticalScrollBar().setValue(step * 220)
        view.viewport().repaint()
        app.processEvents()
        times.append((time.time() - t0) * 1000)
    return {"rows": model.rowCount(), "events": stats["events"], "load_s": load_s,
            "painted_per_frame": painted, "median_ms": statistics.median(times),
            "p95_ms": sorted(times)[int(len(times) * 0.95)], "view": view}

light = measure(LIGHT)
print(f"virtualisation: {light['rows']:,} rows, {light['painted_per_frame']} painted "
      f"per frame ({light['painted_per_frame']/light['rows']*100:.4f}% of the model)")
print(f"load {light['load_s']:.2f}s · median frame {light['median_ms']:.1f} ms · "
      f"p95 {light['p95_ms']:.1f} ms")
light["view"].grab().save(str(BASE / "01_timeline_100k_light.png"))
dark = measure(DARK)
dark["view"].grab().save(str(BASE / "02_timeline_100k_dark.png"))
print(f"dark: {dark['rows']:,} rows, {dark['painted_per_frame']} painted, "
      f"median {dark['median_ms']:.1f} ms")
print("SHOTS:", sorted(p.name for p in BASE.glob("*.png")))
