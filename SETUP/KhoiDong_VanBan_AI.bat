@echo off
setlocal
for %%I in ("%~dp0..") do set "PROJECT_ROOT=%%~fI"
cd /d "%PROJECT_ROOT%"

set "PYTHON_EXE=%PROJECT_ROOT%\.venv\Scripts\python.exe"
if exist "%PYTHON_EXE%" goto python_found
set "PYTHON_EXE="
for /f "delims=" %%I in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PYTHON_EXE=%%I"
if not defined PYTHON_EXE for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PYTHON_EXE=%%I"
if not defined PYTHON_EXE goto python_error

:python_found
if not exist "%PROJECT_ROOT%\app_server.py" goto server_file_error
if not exist "%PROJECT_ROOT%\OCR.py" goto server_file_error
"%PYTHON_EXE%" --version >nul 2>&1
if errorlevel 1 goto python_error

set "SERVER_PORT=8765"
set "MAX_SERVER_PORT=8795"
echo Python: %PYTHON_EXE%
echo Dang kiem tra may chu VANBAN AI...

:check_server_port
call :server_ready
if not errorlevel 1 goto open_web

call :port_in_use
if errorlevel 1 goto start_server

if %SERVER_PORT% GEQ %MAX_SERVER_PORT% goto port_conflict
set /a SERVER_PORT+=1
echo Cong dang bi chiem hoac khong phai may chu VANBAN AI, thu cong %SERVER_PORT%...
goto check_server_port

:start_server
set "VANBAN_AI_PORT=%SERVER_PORT%"
echo Dang khoi dong may chu OCR tai cong %SERVER_PORT%...
start "VANBAN AI Server" /min "%PYTHON_EXE%" -u "%PROJECT_ROOT%\app_server.py"

set "RETRY=0"
:wait_server
call :server_ready
if not errorlevel 1 goto open_web
if %RETRY% GEQ 20 goto server_error
ping 127.0.0.1 -n 2 >nul
set /a RETRY+=1
goto wait_server

:server_ready
"%PYTHON_EXE%" -c "import json, urllib.request; opener = urllib.request.build_opener(urllib.request.ProxyHandler({})); response = opener.open('http://127.0.0.1:%SERVER_PORT%/api/health', timeout=2); raise SystemExit(0 if json.load(response).get('status') == 'ok' else 1)" >nul 2>&1
if not errorlevel 1 exit /b 0
exit /b 1

:port_in_use
"%PYTHON_EXE%" -c "import socket; connection = socket.create_connection(('127.0.0.1', %SERVER_PORT%), timeout=1); connection.close()" >nul 2>&1
if not errorlevel 1 exit /b 0
exit /b 1

:open_web
echo Dang mo giao dien VANBAN AI...
start "" "http://127.0.0.1:%SERVER_PORT%/"
if errorlevel 1 echo Khong mo duoc trinh duyet tu dong. Hay truy cap http://127.0.0.1:%SERVER_PORT%/
exit /b 0

:python_error
echo.
echo Khong tim thay Python co the chay he thong.
echo Hay chay SETUP\CaiDat_VANBAN_AI.bat de cai Python va cac thu vien can thiet.
pause
exit /b 1

:server_file_error
echo.
echo Khong tim thay OCR.py hoac app_server.py trong thu muc VANBAN_AI:
echo "%PROJECT_ROOT%"
echo Hay giai nen hoac sao chep day du ma nguon VANBAN_AI.
pause
exit /b 1

:port_conflict
echo.
echo Khong tim thay cong trong khoang 8765-%MAX_SERVER_PORT% de chay API VANBAN AI.
echo Cac tien trinh dang chay khong bi dung de tranh gian doan OCR.
echo Hay dong hoac doi cong cac ung dung khong lien quan, sau do chay lai file nay.
pause
exit /b 1

:server_error
echo.
echo Khong xac nhan duoc API OCR dung dinh dang tren cong %SERVER_PORT% sau 20 giay.
echo Kiem tra loi khoi dong tai: "%PROJECT_ROOT%\server.log"
echo Neu log trong khong co chi tiet, hay chay lai SETUP\CaiDat_VANBAN_AI.bat.
echo Kiem tra Python va cac thu vien OCR neu may chu khong khoi dong.
pause
exit /b 1
