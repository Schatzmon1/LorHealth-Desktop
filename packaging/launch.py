"""PyInstaller entry point: import the app as a package, then run it."""
from health.app import main

if __name__ == "__main__":
    raise SystemExit(main())
