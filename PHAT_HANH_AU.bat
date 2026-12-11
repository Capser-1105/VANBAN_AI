@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title VANBAN AI - Phat hanh
set "REPO=Capser-1105/VANBAN_AI"

where git >nul 2>nul
if errorlevel 1 (
  echo Khong tim thay Git. Can chay lenh phat hanh trong checkout Git cua VANBAN_AI.
  goto :failed
)
set "GIT_ROOT="
set "GIT_ERROR_FILE=%TEMP%\vanban-ai-git-check-%RANDOM%-%RANDOM%.txt"
for /f "delims=" %%I in ('git rev-parse --show-toplevel 2^>"%GIT_ERROR_FILE%"') do set "GIT_ROOT=%%I"
if not defined GIT_ROOT (
  echo Thu muc dang chay batch: "%CD%"
  echo Git khong tim thay checkout tai thu muc nay hoac tu choi truy cap:
  if exist "%GIT_ERROR_FILE%" type "%GIT_ERROR_FILE%"
  del "%GIT_ERROR_FILE%" >nul 2>nul
  echo Thu muc nay khong phai checkout Git. Khong the day commit/tag len GitHub.
  echo Hay chay PHAT_HANH_AU.bat tu ban clone VANBAN_AI co thu muc .git.
  goto :failed
)
del "%GIT_ERROR_FILE%" >nul 2>nul
set "REPO_PREFIX="
for /f "delims=" %%I in ('git rev-parse --show-prefix 2^>nul') do set "REPO_PREFIX=%%I"
if defined REPO_PREFIX (
  echo Hay chay batch tai thu muc goc Git: %GIT_ROOT%
  goto :failed
)
if not exist "SETUP\build_client_package.py" (
  echo Khong tim thay bo dong goi cua VANBAN AI.
  goto :failed
)
where python >nul 2>nul
if errorlevel 1 (
  echo Khong tim thay Python tren may phat hanh.
  goto :failed
)
python -c "import sys; raise SystemExit(1 if sys.version_info < (3, 10) else 0)"
if errorlevel 1 (
  echo Can Python 3.10 tro len.
  goto :failed
)

echo Kiem tra GitHub CLI va quyen truy cap repository...
call :find_gh
if errorlevel 1 (
  echo Khong tim thay GitHub CLI. Hay cai gh tu https://cli.github.com/ roi chay lai.
  goto :failed
)
"%GH_EXE%" auth status --hostname github.com >nul 2>nul
if errorlevel 1 (
  rem An invalid environment token overrides credentials saved by GitHub CLI.
  set "GH_TOKEN="
  set "GITHUB_TOKEN="
  "%GH_EXE%" auth status --hostname github.com >nul 2>nul
)
if errorlevel 1 (
  echo Chua co dang nhap GitHub duoc luu. Dang mo dang nhap mot lan...
  "%GH_EXE%" auth login --hostname github.com --git-protocol https --web
  if errorlevel 1 goto :failed
)
"%GH_EXE%" auth status --hostname github.com
if errorlevel 1 goto :failed
"%GH_EXE%" auth setup-git
if errorlevel 1 goto :failed
"%GH_EXE%" repo view "%REPO%" --json nameWithOwner --jq .nameWithOwner >nul
if errorlevel 1 (
  echo Dang nhap da xac thuc, nhung khong doc duoc repository %REPO%.
  echo Kiem tra dung tai khoan GitHub va quyen truy cap repository.
  goto :failed
)
powershell.exe -NoProfile -Command "$u=(git remote get-url origin 2>$null); if ($LASTEXITCODE -ne 0 -or $u -notmatch '(?i)github\.com[:/]Capser-1105/VANBAN_AI(?:\.git)?$') { exit 1 }"
if errorlevel 1 (
  echo Remote origin khong tro den github.com/%REPO%. Dung phat hanh.
  goto :failed
)

echo Dang tinh phien ban stable tiep theo...
set "VERSION_FILE=%TEMP%\vanban-ai-next-version-%RANDOM%-%RANDOM%.txt"
python SETUP\client_package\client_updater.py next-release-version > "%VERSION_FILE%"
if errorlevel 1 (
  if exist "%VERSION_FILE%" type "%VERSION_FILE%"
  del "%VERSION_FILE%" >nul 2>nul
  goto :failed
)
set "VERSION="
set /p "VERSION="<"%VERSION_FILE%"
del "%VERSION_FILE%" >nul 2>nul
if not defined VERSION (
  echo Khong tinh duoc phien ban tiep theo tu GitHub Releases.
  goto :failed
)
set "VERSION=v%VERSION%"
python SETUP\client_package\client_updater.py validate-release-version --version "%VERSION%"
if errorlevel 1 (
  echo Phien ban moi phai cao hon ban stable tren GitHub.
  goto :failed
)
"%GH_EXE%" release view "%VERSION%" --repo "%REPO%" >nul 2>nul
if not errorlevel 1 (
  echo Release %VERSION% da ton tai. Khong ghi de release cu.
  goto :failed
)

set "STATUS_FILE=%TEMP%\vanban-ai-git-status-%RANDOM%-%RANDOM%.txt"
git status --porcelain > "%STATUS_FILE%"
for %%Z in ("%STATUS_FILE%") do if %%~zZ GTR 0 goto :dirty
del "%STATUS_FILE%" >nul 2>nul

set "DEFAULT_BRANCH_FILE=%TEMP%\vanban-ai-default-branch-%RANDOM%-%RANDOM%.txt"
"%GH_EXE%" repo view "%REPO%" --json defaultBranchRef --jq .defaultBranchRef.name > "%DEFAULT_BRANCH_FILE%"
if errorlevel 1 goto :failed
set "DEFAULT_BRANCH="
set /p "DEFAULT_BRANCH="<"%DEFAULT_BRANCH_FILE%"
del "%DEFAULT_BRANCH_FILE%" >nul 2>nul
if not defined DEFAULT_BRANCH goto :failed
for /f "delims=" %%I in ('git branch --show-current') do set "CURRENT_BRANCH=%%I"
if /I not "%CURRENT_BRANCH%"=="%DEFAULT_BRANCH%" (
  echo Dang o nhanh %CURRENT_BRANCH%; can chuyen sang nhanh mac dinh %DEFAULT_BRANCH%.
  goto :failed
)

echo Kiem tra nhanh %DEFAULT_BRANCH% va commit tren GitHub...
git fetch origin "+refs/heads/%DEFAULT_BRANCH%:refs/remotes/origin/%DEFAULT_BRANCH%" --tags
if errorlevel 1 goto :failed
git merge-base --is-ancestor "origin/%DEFAULT_BRANCH%" HEAD
if errorlevel 1 (
  echo Commit local chua bao gom commit moi nhat tren GitHub.
  echo Hay pull/merge nhanh mac dinh, giai quyet xung dot, commit roi chay lai.
  goto :failed
)
set "COMMIT_SHA="
for /f "delims=" %%I in ('git rev-parse HEAD') do set "COMMIT_SHA=%%I"
if not defined COMMIT_SHA goto :failed

echo Kiem tra danh tinh GitHub de tao tag...
set "GH_LOGIN="
set "GH_USER_ID="
for /f "delims=" %%I in ('"%GH_EXE%" api user --jq .login 2^>nul') do set "GH_LOGIN=%%I"
for /f "delims=" %%I in ('"%GH_EXE%" api user --jq .id 2^>nul') do set "GH_USER_ID=%%I"
if not defined GH_LOGIN (
  echo Khong lay duoc tai khoan GitHub dang nhap de tao tag.
  goto :failed
)
if not defined GH_USER_ID (
  echo Khong lay duoc ID tai khoan GitHub de tao tag.
  goto :failed
)

git ls-remote --exit-code --tags origin "refs/tags/%VERSION%" >nul 2>nul
if not errorlevel 1 (
  echo Tag %VERSION% da ton tai tren GitHub. Khong tao tag trung.
  goto :failed
)
git show-ref --verify --quiet "refs/tags/%VERSION%"
if not errorlevel 1 (
  echo Tag %VERSION% da ton tai o local. Hay kiem tra truoc khi phat hanh.
  goto :failed
)

echo Day commit %COMMIT_SHA% len nhanh %DEFAULT_BRANCH%...
git push origin "HEAD:refs/heads/%DEFAULT_BRANCH%"
if errorlevel 1 goto :failed

echo Tao tag %VERSION% tai commit vua day...
git -c user.name="%GH_LOGIN%" -c user.email="%GH_USER_ID%+%GH_LOGIN%@users.noreply.github.com" tag -a "%VERSION%" -m "VANBAN AI %VERSION%" "%COMMIT_SHA%"
if errorlevel 1 goto :failed
git push origin "refs/tags/%VERSION%"
if errorlevel 1 (
  echo Khong day duoc tag. Tag local duoc giu lai de kiem tra; khong tu dong xoa.
  goto :failed
)

echo.
echo Da day commit va tag %VERSION% len GitHub.
echo GitHub Actions se checkout dung tag, dong goi va tao Release kem hai goi may khach.
echo Theo doi: https://github.com/%REPO%/actions
echo Release: https://github.com/%REPO%/releases/tag/%VERSION%
pause
exit /b 0

:dirty
echo Working tree chua sach. Hay commit cac thay doi can phat hanh truoc khi chay batch.
echo Batch khong tu dong commit file de tranh dua nham du lieu vao release.
del "%STATUS_FILE%" >nul 2>nul
goto :failed

:failed
echo.
echo Phat hanh dung lai an toan; kiem tra loi phia tren. Khong ghi de release cu.
pause
exit /b 1

:find_gh
set "GH_EXE="
for /f "delims=" %%I in ('where.exe gh.exe 2^>nul') do call :try_gh "%%I"
if defined GH_EXE exit /b 0
call :try_gh "%LOCALAPPDATA%\Programs\GitHub CLI\gh.exe"
if defined GH_EXE exit /b 0
call :try_gh "%LOCALAPPDATA%\Microsoft\WinGet\Links\gh.exe"
if defined GH_EXE exit /b 0
call :try_gh "%ProgramFiles%\GitHub CLI\gh.exe"
if defined GH_EXE exit /b 0
for /f "delims=" %%I in ('powershell.exe -NoProfile -Command "Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\GitHub.cli_*') -Filter gh.exe -Recurse -ErrorAction SilentlyContinue ^| ForEach-Object { $_.FullName }"') do call :try_gh "%%I"
if defined GH_EXE exit /b 0
exit /b 1

:try_gh
if defined GH_EXE exit /b 0
set "GH_CANDIDATE=%~1"
if not exist "%GH_CANDIDATE%" exit /b 1
"%GH_CANDIDATE%" --version >nul 2>nul
if errorlevel 1 exit /b 1
set "GH_EXE=%GH_CANDIDATE%"
exit /b 0
