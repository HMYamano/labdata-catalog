@echo off
cd /d "%~dp0"
uv sync --locked --quiet
if errorlevel 1 (
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" app\desktop.py
