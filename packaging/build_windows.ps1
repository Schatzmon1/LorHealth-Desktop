# Build PersonalHealth.exe on Windows.
# Run from the repository root in PowerShell:  .\packaging\build_windows.ps1
$ErrorActionPreference = "Stop"

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install ".[dev]"
python -m pip install pyinstaller

Write-Host "Running the test suite before packaging..."
python -m pytest -q

Write-Host "Building..."
python -m PyInstaller --clean --noconfirm packaging\personal_health.spec

Write-Host ""
Write-Host "Built: dist\PersonalHealth\PersonalHealth.exe"
Write-Host "Smoke test (no window): dist\PersonalHealth\PersonalHealth.exe --check"
Write-Host ""
Write-Host "This script does not prove the app launches on a clean machine."
Write-Host "That check has to run on a machine without Python installed."
