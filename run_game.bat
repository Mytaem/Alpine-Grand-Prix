@echo off
cd /d "%~dp0"
setlocal
set "PYTHONUTF8=1"
if exist ".venv-game\Scripts\python.exe" (
    ".venv-game\Scripts\python.exe" --version >nul 2>&1
    if not errorlevel 1 (
        ".venv-game\Scripts\python.exe" game_extreme.py %*
        if errorlevel 1 pause
        exit /b
    )
)
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" --version >nul 2>&1
    if not errorlevel 1 (
        ".venv\Scripts\python.exe" game_extreme.py %*
        if errorlevel 1 pause
        exit /b
    )
)
where py >nul 2>&1
if not errorlevel 1 (
    py -3 game_extreme.py %*
    if errorlevel 1 pause
    exit /b
)
where python >nul 2>&1
if not errorlevel 1 (
    python game_extreme.py %*
    if errorlevel 1 pause
    exit /b
)
echo Khong tim thay Python. Hay cai Python 3.11 hoac 3.12 kem Tcl/Tk.
pause
