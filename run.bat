@echo off
rem Starts SQL Application. The first run installs what it needs into .venv.
setlocal
cd /d "%~dp0"

fc /b requirements.txt .venv\installed.txt >nul 2>&1
if not errorlevel 1 goto start

set "PY=py -3"
where py >nul 2>&1 || set "PY=python"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 (
    echo Python 3.10 or newer is needed. Get it from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" in the installer.
    pause
    exit /b 1
)

echo Setting up. This takes a minute or two and happens only once...
%PY% -m venv .venv || goto failed
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt || goto failed
copy /y requirements.txt .venv\installed.txt >nul

:start
start "" .venv\Scripts\pythonw.exe -m sqlapp
exit /b 0

:failed
echo.
echo Setup didn't finish. The messages above say why.
pause
exit /b 1
