# PyInstaller spec — one folder, no console, no network libraries bundled.
# Build on Windows:  pyinstaller packaging/personal_health.spec
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# every path is anchored on this file, so the build works from any directory
ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

hidden = (
    collect_submodules("reportlab")
    + collect_submodules("matplotlib")
    + ["PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets",
       # the Reports screen shows the PDF on screen and prints it
       "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtPrintSupport",
       *collect_submodules("health"),
       "cryptography.hazmat.primitives.ciphers.aead"]
)
# Windows has no time zone database of its own that Python can read, so the
# tzdata package has to travel with the app
try:
    tz_datas = collect_data_files("tzdata")
    hidden += collect_submodules("tzdata")
except Exception:
    tz_datas = []

datas = (
    collect_data_files("reportlab") + tz_datas
    + [(os.path.join(ROOT, "health", "db", "schema.sql"), "health/db"),       # the DDL ships with the app
       (os.path.join(ROOT, "health", "db", "migrations", "*.sql"), "health/db/migrations"),
       (os.path.join(ROOT, "health", "data", "*.json.gz"), "health/data")]   # and every upgrade
)

a = Analysis(
    # a launcher, not health/app.py: run as a script, app.py has no package and
    # its relative imports fail before the window opens
    [os.path.join(SPECPATH, "launch.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    # Qt networking, web engine and multimedia are excluded: this app has no
    # network code, and shipping the modules would only invite a regression
    # NB: do NOT exclude "unittest". matplotlib imports it at import time, via
    # pyparsing.testing, so excluding it crashes every chart (Patterns, and the
    # PDF report that embeds charts) in the frozen build. tests/test_packaging.py
    # guards this. Qt modules the app never imports are safe to drop.
    # The second group are big optional libraries that other packages import
    # "if available". The app uses none of them, but on a PC where they are
    # installed (torch, OpenCV, SciPy...) PyInstaller follows those optional
    # imports and the build grows from ~200 MB to ~1 GB. Listing them keeps the
    # build the same size whatever else is installed.
    excludes=["PySide6.QtNetwork", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.QtMultimedia", "PySide6.QtBluetooth", "PySide6.QtNfc",
              "tkinter",
              "torch", "torchvision", "torchaudio", "tensorflow", "cv2", "imageio",
              "imageio_ffmpeg", "scipy", "pandas", "numba", "llvmlite", "sqlalchemy",
              "greenlet", "lxml", "pyphen", "IPython", "jupyter", "notebook",
              "coverage", "psutil", "yaml", "win32com", "pythonwin", "zmq"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="PersonalHealth",
    debug=False,
    strip=False,
    upx=False,
    console=False,                 # a window, not a terminal
    icon=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="PersonalHealth")
