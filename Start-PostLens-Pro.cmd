@echo off
setlocal
cd /d "%~dp0"
title PostLens Pro - live internship outreach
if exist ".venv\Scripts\python.exe" goto deps
echo Creating Python 3.12 environment...
py -3.12 -m venv .venv 2>nul
if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if not exist ".venv\Scripts\python.exe" goto failure
:deps
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import flask, pandas, reportlab" >nul 2>nul
if not errorlevel 1 goto run
echo Installing free dependencies...
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto failure
:run
set PORT=5050
echo PostLens Pro: http://127.0.0.1:5050/pro/  (demo inbox at http://127.0.0.1:5050/)
start "" http://127.0.0.1:5050/pro/
"%PY%" app.py
if errorlevel 1 goto failure
exit /b 0
:failure
echo Setup failed. Install Python 3.12 from python.org and retry.
pause
exit /b 1
