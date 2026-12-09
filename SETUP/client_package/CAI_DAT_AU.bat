@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0CAI_DAT_AU.ps1"
if errorlevel 1 (
    echo.
    echo Cai dat chua hoan tat. Xem loi phia tren va chay lai CAI_DAT_AU.bat.
    pause
    exit /b 1
)
exit /b 0
