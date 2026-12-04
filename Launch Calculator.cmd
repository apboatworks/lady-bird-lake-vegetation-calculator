@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto setup_failed
)

".venv\Scripts\python.exe" -c "import numpy, PIL, rasterio, shapely, tkinter; from zoneinfo import ZoneInfo; ZoneInfo('America/Chicago')" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto setup_failed
)

".venv\Scripts\python.exe" app.py
if errorlevel 1 goto setup_failed
exit /b 0

:setup_failed
echo.
echo The calculator could not start. Check Python 3.11 or later and your internet connection.
pause
exit /b 1
