@echo off
setlocal
cd /d "%~dp0"
echo Dang cai dat VANBAN AI cho may tinh nay...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0CaiDat_VANBAN_AI.ps1"
if errorlevel 1 (
    echo.
    echo Cai dat chua hoan tat. Xem thong bao loi phia tren va chay lai file nay.
    pause
    exit /b 1
)
echo.
echo Cai dat thanh cong. Mo VANBAN_AI.exe tren Desktop de chay he thong.
pause
exit /b 0
