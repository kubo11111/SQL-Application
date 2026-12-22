@echo off
rem Builds dist\SQLApplication.exe, which runs on Windows PCs without Python.
setlocal
cd /d "%~dp0"

if not exist .venv\Scripts\python.exe (
    echo Double-click run.bat once first, then run this again.
    pause
    exit /b 1
)
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements-dev.txt || goto failed
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name SQLApplication --paths . --collect-submodules keyring.backends sqlapp\__main__.py || goto failed
echo.
echo Done: dist\SQLApplication.exe
pause
exit /b 0

:failed
echo.
echo The build didn't finish. The messages above say why.
pause
exit /b 1
