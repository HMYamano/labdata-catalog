@echo off
cd /d "%~dp0"
uv run --locked python scanner\labdata_scan.py
if errorlevel 1 pause
