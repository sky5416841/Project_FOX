@echo off
cd /d "%~dp0"
python practice_web.py --open
if errorlevel 1 pause
