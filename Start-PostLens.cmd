@echo off
setlocal
cd /d "%~dp0"
title PostLens - local demo
if exist ".venv\Scripts\python.exe" goto run
echo Creating the local Python environment...
where py >nul 2>nul
if errorlevel 1 goto python
py -3 -m venv .venv
if errorlevel 1 goto python
goto run
:python
python -m venv .venv
if errorlevel 1 goto failure
:run
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import sys; sys.exit(sys.version_info < (3, 10))"
if errorlevel 1 goto failure
"%PY%" -c "import flask, pandas, pytest, reportlab" >nul 2>nul
if not errorlevel 1 goto tests
echo Installing the required Python packages...
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto failure
:tests
echo Checking the demo...
"%PY%" -m pytest -q
if errorlevel 1 goto failure
"%PY%" launch.py
if errorlevel 1 goto failure
exit /b 0
:failure
echo Setup failed. Check the message above and the README.
echo Python 3.10 or newer and internet for first setup are required.
echo You can also open PostLens-Offline.html directly.
pause
exit /b 1
