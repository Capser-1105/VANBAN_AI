$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$packageRoot = $PSScriptRoot
$payloadRoot = Join-Path $packageRoot "payload"
$localAppData = [Environment]::GetFolderPath("LocalApplicationData")
$installRoot = Join-Path $localAppData "Programs\VANBAN_AI"
$venvPython = Join-Path $installRoot ".venv\Scripts\python.exe"
$incompleteMarker = Join-Path $installRoot ".client-install-incomplete"
$logPath = Join-Path $installRoot "setup.log"
$transcriptStarted = $false

function Get-PythonCandidates {
    $candidates = New-Object 'System.Collections.Generic.List[string]'
    foreach ($command in @(Get-Command python.exe -All -ErrorAction SilentlyContinue)) {
        if ($command.Source) { $candidates.Add([string]$command.Source) }
    }

    $previousErrorAction = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        foreach ($path in @(where.exe python.exe 2>$null)) {
            if ($path -match '^[A-Za-z]:\\.*python\.exe$') { $candidates.Add([string]$path) }
        }
        # List installed runtimes. Do not invoke py -3.11: recent py launchers
        # throw when that runtime is missing, before the installer can fall back.
        $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
        if ($launcher) {
            foreach ($line in @(& $launcher.Source -0p 2>$null)) {
                if ([string]$line -match '(?i)([A-Z]:\\.*?python\.exe)\s*$') {
                    $candidates.Add($Matches[1])
                }
            }
        }
    }
    finally { $ErrorActionPreference = $previousErrorAction }

    foreach ($version in @("313", "312", "311")) {
        foreach ($base in @($env:LOCALAPPDATA, $env:ProgramFiles, ${env:ProgramFiles(x86)}, "C:")) {
            if (-not $base) { continue }
            foreach ($relative in @("Programs\Python\Python$version\python.exe", "Python$version\python.exe")) {
                $path = Join-Path $base $relative
                if (Test-Path -LiteralPath $path) { $candidates.Add($path) }
            }
        }
    }
    foreach ($registryRoot in @(
        "HKCU:\SOFTWARE\Python\PythonCore",
        "HKLM:\SOFTWARE\Python\PythonCore",
        "HKLM:\SOFTWARE\WOW6432Node\Python\PythonCore"
    )) {
        if (-not (Test-Path -LiteralPath $registryRoot)) { continue }
        foreach ($versionKey in Get-ChildItem -LiteralPath $registryRoot -ErrorAction SilentlyContinue) {
            if ($versionKey.PSChildName -notmatch '^3\.(11|12|13)') { continue }
            $installKey = Join-Path $versionKey.PSPath "InstallPath"
            if (-not (Test-Path -LiteralPath $installKey)) { continue }
            $directory = (Get-Item -LiteralPath $installKey).GetValue("")
            if ($directory) {
                $path = Join-Path $directory "python.exe"
                if (Test-Path -LiteralPath $path) { $candidates.Add($path) }
            }
        }
    }
    return @($candidates | Select-Object -Unique)
}

function Find-CompatiblePython {
    $compatible = @()
    foreach ($candidatePath in Get-PythonCandidates) {
        if (-not (Test-Path -LiteralPath $candidatePath)) { continue }
        $previousErrorAction = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $version = & $candidatePath -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}' if sys.platform == 'win32' and sys.maxsize > 2**32 and (3, 11) <= sys.version_info[:2] < (3, 14) else '')" 2>$null
            $exitCode = $LASTEXITCODE
        }
        catch { $version = ""; $exitCode = 1 }
        finally { $ErrorActionPreference = $previousErrorAction }
        if ($exitCode -eq 0 -and $version -match '^3\.(11|12|13)$') {
            $compatible += [pscustomobject]@{ Version = [version]$version; Path = [string]$candidatePath }
        }
    }
    $selected = $compatible | Sort-Object Version -Descending | Select-Object -First 1
    if ($selected) { return $selected.Path }
    return $null
}

function Find-Winget {
    $command = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($command) {
        return [string]$command.Source
    }

    $knownPath = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\winget.exe"
    if (Test-Path -LiteralPath $knownPath) {
        return $knownPath
    }

    $appInstaller = Get-AppxPackage -Name Microsoft.DesktopAppInstaller `
        -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($appInstaller -and $appInstaller.InstallLocation) {
        $packageWinget = Join-Path $appInstaller.InstallLocation "winget.exe"
        if (Test-Path -LiteralPath $packageWinget) {
            return $packageWinget
        }
    }
    return $null
}

function Install-CompatiblePython {
    $winget = Find-Winget
    if ($winget) {
        Write-Host "Khong tim thay Python tuong thich; dang cai Python 3.13 bang winget..."
        $previousErrorAction = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & $winget install --exact --id "Python.Python.3.13" --source winget --silent `
            --accept-package-agreements --accept-source-agreements 2>&1 | Out-Host
        $wingetExitCode = $LASTEXITCODE
        $ErrorActionPreference = $previousErrorAction
        if ($wingetExitCode -eq 0) {
            for ($attempt = 0; $attempt -lt 20; $attempt++) {
                $installed = Find-CompatiblePython
                if ($installed) {
                    return $installed
                }
                Start-Sleep -Seconds 1
            }
        }
        else {
            Write-Host "winget khong cai duoc Python; thu bo cai chinh thuc."
        }
    }

    $installerPath = $null
    $installDirectory = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try {
        Write-Host "Dang tim ban Python 3.13 x64 moi nhat tren python.org..."
        $index = Invoke-WebRequest -Uri "https://www.python.org/ftp/python/" `
            -UseBasicParsing -TimeoutSec 60
        $versions = @(
            [regex]::Matches($index.Content, 'href="(?<version>3\.13\.\d+)/"') |
                ForEach-Object { $_.Groups["version"].Value } |
                Sort-Object -Unique
        ) | Sort-Object { [version]$_ } -Descending
        $version = $null
        foreach ($candidateVersion in $versions) {
            $releaseIndex = Invoke-WebRequest `
                -Uri "https://www.python.org/ftp/python/$candidateVersion/" `
                -UseBasicParsing -TimeoutSec 60
            $expectedInstaller = "python-$candidateVersion-amd64.exe"
            if ($releaseIndex.Content.Contains($expectedInstaller)) {
                $version = $candidateVersion
                break
            }
        }
        if (-not $version) { throw "Khong tim thay bo cai Python 3.13 x64 tren python.org." }

        $installerPath = Join-Path $env:TEMP ("python-{0}-amd64.exe" -f $version)
        $installerUri = "https://www.python.org/ftp/python/$version/python-$version-amd64.exe"
        Invoke-WebRequest -Uri $installerUri -OutFile $installerPath `
            -UseBasicParsing -TimeoutSec 600
        & $installerPath /quiet "InstallAllUsers=0" "PrependPath=0" `
            "Include_launcher=1" "Include_test=0" "TargetDir=$installDirectory"
        if ($LASTEXITCODE -notin @(0, 3010)) {
            throw "Bo cai Python that bai (ma loi $LASTEXITCODE)."
        }
    }
    finally {
        if ($installerPath) {
            Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
        }
    }

    $installed = Find-CompatiblePython
    if (-not $installed) {
        throw "Khong tim thay Python 3.11, 3.12 hoac 3.13 64-bit sau khi cai dat."
    }
    return $installed
}

function Install-WingetPackage([string]$PackageId) {
    $winget = Find-Winget
    if (-not $winget) {
        Write-Host "Khong tim thay winget; se thu bo cai chinh thuc cho $PackageId."
        return $false
    }
    & $winget install --exact --id $PackageId --source winget --silent `
        --accept-package-agreements --accept-source-agreements 2>&1 | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Write-Host "winget khong cai duoc $PackageId (ma loi $LASTEXITCODE); se thu bo cai chinh thuc."
        return $false
    }
    return $true
}

function Find-Tesseract {
    $command = Get-Command tesseract.exe -ErrorAction SilentlyContinue
    if ($command) {
        return [string]$command.Source
    }
    foreach ($candidate in @(
        "C:\Program Files\Tesseract-OCR\tesseract.exe",
        "C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"
    )) {
        if (Test-Path -LiteralPath $candidate) {
            return $candidate
        }
    }
    return $null
}

function Test-Tesseract {
    return [bool](Find-Tesseract)
}

function Install-TesseractDirect {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $release = Invoke-RestMethod `
        -Uri "https://api.github.com/repos/UB-Mannheim/tesseract/releases/latest" `
        -Headers @{ "User-Agent" = "VANBAN-AI-Installer" } `
        -TimeoutSec 60
    if ($release.draft -or $release.prerelease) {
        throw "GitHub khong tra ve ban Tesseract stable."
    }
    $asset = @($release.assets | Where-Object {
        $_.name -match '^tesseract-ocr-w64-setup-.+\.exe$'
    } | Select-Object -First 1)
    if (-not $asset -or -not $asset[0].browser_download_url) {
        throw "Khong tim thay bo cai Tesseract x64 chinh thuc tren GitHub."
    }

    $installerPath = Join-Path $env:TEMP (
        "tesseract-setup-" + [guid]::NewGuid().ToString("N") + ".exe"
    )
    try {
        Write-Host "Dang tai Tesseract x64 tu UB-Mannheim..."
        Invoke-WebRequest -Uri $asset[0].browser_download_url `
            -OutFile $installerPath -UseBasicParsing -TimeoutSec 300
        if ((Get-Item -LiteralPath $installerPath).Length -lt 10000000) {
            throw "Bo cai Tesseract tai ve khong day du."
        }
        $arguments = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /DIR="C:\Program Files\Tesseract-OCR"'
        $process = Start-Process -FilePath $installerPath `
            -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -notin @(0, 3010)) {
            throw "Bo cai Tesseract that bai (ma loi $($process.ExitCode))."
        }
    }
    finally {
        Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
    }
}

function Find-LibreOffice {
    $command = Get-Command soffice.exe -ErrorAction SilentlyContinue
    if ($command) {
        return [string]$command.Source
    }
    foreach ($candidate in @(
        "C:\Program Files\LibreOffice\program\soffice.exe",
        "C:\Program Files (x86)\LibreOffice\program\soffice.exe"
    )) {
        if (Test-Path -LiteralPath $candidate) {
            return $candidate
        }
    }
    return $null
}

function Test-LibreOffice {
    return [bool](Find-LibreOffice)
}

function Install-LibreOfficeDirect {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $stableIndex = Invoke-WebRequest `
        -Uri "https://download.documentfoundation.org/libreoffice/stable/" `
        -UseBasicParsing -TimeoutSec 60
    $versions = @(
        [regex]::Matches($stableIndex.Content, 'href="(?<version>\d+\.\d+\.\d+)/"') |
            ForEach-Object { $_.Groups["version"].Value } |
            Sort-Object -Unique
    )
    if (-not $versions.Count) {
        throw "Khong tim thay phien ban LibreOffice stable tren may chu chinh thuc."
    }
    $version = $versions | Sort-Object { [version]$_ } -Descending |
        Select-Object -First 1
    $msiName = "LibreOffice_{0}_Win_x86-64.msi" -f $version
    $msiUri = "https://download.documentfoundation.org/libreoffice/stable/$version/win/x86_64/$msiName"
    $installerPath = Join-Path $env:TEMP (
        "libreoffice-setup-" + [guid]::NewGuid().ToString("N") + ".msi"
    )
    try {
        Write-Host "Dang tai LibreOffice $version tu may chu chinh thuc..."
        Invoke-WebRequest -Uri $msiUri -OutFile $installerPath `
            -UseBasicParsing -TimeoutSec 900
        if ((Get-Item -LiteralPath $installerPath).Length -lt 100000000) {
            throw "Bo cai LibreOffice tai ve khong day du."
        }
        $arguments = '/i "{0}" /qn /norestart' -f $installerPath
        $process = Start-Process -FilePath "msiexec.exe" `
            -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -notin @(0, 3010)) {
            throw "Bo cai LibreOffice that bai (ma loi $($process.ExitCode)); co the can quyen quan tri Windows."
        }
    }
    finally {
        Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
    }
}

function Test-VCRedist {
    $runtime = Get-ItemProperty `
        -LiteralPath "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" `
        -ErrorAction SilentlyContinue
    return [bool]($runtime -and $runtime.Installed -eq 1)
}

function Install-VCRedistDirect {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $installerPath = Join-Path $env:TEMP (
        "vc-redist-x64-" + [guid]::NewGuid().ToString("N") + ".exe"
    )
    try {
        Write-Host "Dang tai Microsoft Visual C++ Redistributable x64..."
        Invoke-WebRequest `
            -Uri "https://aka.ms/vs/17/release/vc_redist.x64.exe" `
            -OutFile $installerPath -UseBasicParsing -TimeoutSec 300
        if ((Get-Item -LiteralPath $installerPath).Length -lt 10000000) {
            throw "Bo cai Microsoft Visual C++ Redistributable tai ve khong day du."
        }
        $process = Start-Process -FilePath $installerPath `
            -ArgumentList "/install /quiet /norestart" -Wait -PassThru
        if ($process.ExitCode -notin @(0, 3010)) {
            throw "Cai Microsoft Visual C++ Redistributable that bai (ma loi $($process.ExitCode))."
        }
    }
    finally {
        Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
    }
}

function New-DesktopExecutable {
    $desktop = [Environment]::GetFolderPath("Desktop")
    if (-not $desktop) {
        throw "Khong xac dinh duoc Desktop cua nguoi dung."
    }
    $sourceExe = Join-Path $installRoot "VANBAN_AI.exe"
    $desktopExe = Join-Path $desktop "VANBAN_AI.exe"
    Copy-Item -LiteralPath $sourceExe -Destination $desktopExe -Force
    $oldShortcut = Join-Path $desktop "VANBAN AI.lnk"
    if (Test-Path -LiteralPath $oldShortcut) {
        Remove-Item -LiteralPath $oldShortcut -Force -ErrorAction SilentlyContinue
    }
    return $desktopExe
}

try {
    $requiredPayloadFiles = @(
        "OCR.py",
        "app_server.py",
        "models\paddleocr\PP-DocLayout_plus-L_infer\inference.pdiparams",
        "models\paddleocr\PP-OCRv5_mobile_det\inference.pdiparams",
        "models\paddleocr\latin_PP-OCRv5_mobile_rec\inference.pdiparams",
        "models\vietocr\vgg_seq2seq.pth"
    )
    foreach ($relativePath in $requiredPayloadFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $payloadRoot $relativePath))) {
            throw "Goi cai thieu tep hoac mo hinh OCR: $relativePath. Hay tai lai goi CAI_DAT_AU."
        }
    }
    if (-not [Environment]::Is64BitOperatingSystem) {
        throw "VANBAN AI can Windows 64-bit de cai PaddleOCR."
    }
    if (-not (Test-Path -LiteralPath (Join-Path $packageRoot "requirements-windows.txt"))) {
        throw "Goi cai thieu ma nguon hoac mo hinh OCR. Hay tai lai goi CAI_DAT_AU."
    }

    if ((Test-Path -LiteralPath $installRoot) -and
        -not (Test-Path -LiteralPath $incompleteMarker)) {
        throw "VANBAN AI da duoc cai. Hay mo bieu tuong VANBAN AI tren Desktop."
    }
    if (-not (Test-Path -LiteralPath $installRoot)) {
        New-Item -ItemType Directory -Path $installRoot -Force | Out-Null
        Set-Content -LiteralPath $incompleteMarker -Value "Installation in progress" -Encoding ASCII
    }
    Start-Transcript -Path $logPath -Append | Out-Null
    $transcriptStarted = $true

    Write-Host "1/6 - Tim Python 64-bit tuong thich (3.11-3.13)..."
    $pythonExe = Find-CompatiblePython
    if (-not $pythonExe) {
        $pythonExe = Install-CompatiblePython
    }
    Write-Host "Python: $pythonExe"

    Write-Host "2/6 - Tao moi truong rieng cho VANBAN AI..."
    if (Test-Path -LiteralPath $venvPython) {
        $previousErrorAction = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $existingVenvVersion = & $venvPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            $venvExitCode = $LASTEXITCODE
        }
        catch { $existingVenvVersion = ""; $venvExitCode = 1 }
        finally { $ErrorActionPreference = $previousErrorAction }
        if ($venvExitCode -ne 0 -or $existingVenvVersion -notmatch '^3\.(11|12|13)$') {
            Write-Host "Moi truong Python cu khong tuong thich; dang tao lai rieng moi truong .venv..."
            Remove-Item -LiteralPath (Join-Path $installRoot ".venv") -Recurse -Force
        }
    }
    if (-not (Test-Path -LiteralPath $venvPython)) {
        & $pythonExe -m venv (Join-Path $installRoot ".venv")
        if ($LASTEXITCODE -ne 0) {
            throw "Khong tao duoc moi truong Python .venv."
        }
    }
    $venvVersion = & $venvPython -c "import sys; print('.'.join(map(str, sys.version_info[:2])))"
    if ($LASTEXITCODE -ne 0 -or $venvVersion -notmatch '^3\.(11|12|13)$') {
        throw "Moi truong Python can la Python 3.11, 3.12 hoac 3.13 64-bit."
    }

    Write-Host "3/6 - Sao chep chuong trinh va mo hinh..."
    Copy-Item -Path (Join-Path $payloadRoot "*") `
        -Destination $installRoot -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $packageRoot "client_launcher.py") `
        -Destination (Join-Path $installRoot "client_launcher.py") -Force
    Copy-Item -LiteralPath (Join-Path $packageRoot "client_updater.py") `
        -Destination (Join-Path $installRoot "client_updater.py") -Force
    Copy-Item -LiteralPath (Join-Path $packageRoot "client_version.json") `
        -Destination (Join-Path $installRoot "client_version.json") -Force
    Copy-Item -LiteralPath (Join-Path $packageRoot "requirements-windows.txt") `
        -Destination (Join-Path $installRoot "requirements-windows.txt") -Force
    $configPath = Join-Path $installRoot "config.yaml"
    if (-not (Test-Path -LiteralPath $configPath)) {
        Copy-Item -LiteralPath (Join-Path $installRoot "config.yaml.example") `
            -Destination $configPath
    }
    New-Item -ItemType Directory -Path (Join-Path $installRoot "ThuMucVanBan") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $installRoot "ket_qua") -Force | Out-Null

    Write-Host "4/6 - Cai thu vien Python..."
    & $venvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "Khong cap nhat duoc pip."
    }
    & $venvPython -m pip install -r (Join-Path $installRoot "requirements-windows.txt")
    if ($LASTEXITCODE -ne 0) {
        throw "Cai thu vien that bai. Kiem tra ket noi Internet va setup.log."
    }

    Write-Host "5/6 - Tu tim va cai runtime he thong cho OCR..."
    if (-not (Test-VCRedist)) {
        Install-WingetPackage "Microsoft.VCRedist.2015+.x64" | Out-Null
        if (-not (Test-VCRedist)) {
            Install-VCRedistDirect
        }
        if (-not (Test-VCRedist)) {
            throw "Thieu Microsoft Visual C++ Redistributable x64; hay chay bo cai bang tai khoan co quyen cai ung dung Windows."
        }
    }
    if (-not (Test-Tesseract)) {
        Install-WingetPackage "UB-Mannheim.TesseractOCR" | Out-Null
        if (-not (Test-Tesseract)) {
            Install-TesseractDirect
        }
    }
    if (-not (Test-LibreOffice)) {
        Install-WingetPackage "TheDocumentFoundation.LibreOffice" | Out-Null
        if (-not (Test-LibreOffice)) {
            Install-LibreOfficeDirect
        }
    }
    if (-not (Test-VCRedist) -or -not (Test-Tesseract) -or -not (Test-LibreOffice)) {
        throw "Mot runtime he thong bat buoc chua duoc cai dat. Xem setup.log de biet chi tiet."
    }
    $tessdataDirectory = Join-Path $installRoot "ocr_tessdata"
    $vietnameseData = Join-Path $tessdataDirectory "vie.traineddata"
    New-Item -ItemType Directory -Path $tessdataDirectory -Force | Out-Null
    if (-not (Test-Path -LiteralPath $vietnameseData) -or
        (Get-Item -LiteralPath $vietnameseData).Length -lt 1000000) {
        $downloadPath = Join-Path $env:TEMP (
            "vie-traineddata-" + [guid]::NewGuid().ToString("N") + ".traineddata"
        )
        try {
            Invoke-WebRequest `
                -Uri "https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/main/vie.traineddata" `
                -OutFile $downloadPath -UseBasicParsing -TimeoutSec 300
            if ((Get-Item -LiteralPath $downloadPath).Length -lt 1000000) {
                throw "Du lieu OCR tieng Viet tai ve khong day du."
            }
            Move-Item -LiteralPath $downloadPath -Destination $vietnameseData -Force
        }
        finally {
            Remove-Item -LiteralPath $downloadPath -Force -ErrorAction SilentlyContinue
        }
    }
    if ((Get-Item -LiteralPath $vietnameseData).Length -lt 1000000) {
        throw "Du lieu nhan dang tieng Viet vie.traineddata bi thieu hoac hong."
    }
    $tesseractExe = Find-Tesseract
    $languageList = & $tesseractExe --tessdata-dir $tessdataDirectory --list-langs 2>&1
    $languageText = $languageList -join "`n"
    if ($LASTEXITCODE -ne 0 -or $languageText -notmatch '(?m)^\s*vie\s*$') {
        throw "Tesseract chua doc duoc du lieu nhan dang tieng Viet vie.traineddata."
    }
    $sofficeExe = Find-LibreOffice
    & $sofficeExe --headless --version | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "LibreOffice khong khoi dong duoc sau khi cai dat."
    }

    & $venvPython -c "import yaml, rapidfuzz, pymupdf, PIL, pillow_heif, numpy, pytesseract, paddle, paddlex, paddleocr, docx, openpyxl"
    if ($LASTEXITCODE -ne 0) {
        throw "Mot hoac nhieu thu vien OCR chua san sang."
    }
    & $venvPython -m pip check
    if ($LASTEXITCODE -ne 0) {
        throw "Cac thu vien Python co xung dot hoac thieu phu thuoc."
    }
    & $venvPython (Join-Path $installRoot "OCR.py") --help | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "OCR.py khong khoi dong duoc voi moi truong vua cai."
    }

    Write-Host "6/6 - Tao ung dung va bieu tuong Desktop..."
    $buildRoot = Join-Path $env:TEMP ("vanban-ai-launcher-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $buildRoot -Force | Out-Null
    try {
        $env:PYINSTALLER_CONFIG_DIR = Join-Path $buildRoot "config"
        & $venvPython -m PyInstaller --noconfirm --clean --onefile --windowed `
            --name "VANBAN_AI" `
            --distpath $installRoot `
            --workpath (Join-Path $buildRoot "work") `
            --specpath $buildRoot `
            (Join-Path $installRoot "client_launcher.py")
        if ($LASTEXITCODE -ne 0 -or
            -not (Test-Path -LiteralPath (Join-Path $installRoot "VANBAN_AI.exe"))) {
            throw "Khong tao duoc VANBAN_AI.exe."
        }
    }
    finally {
        Remove-Item -LiteralPath $buildRoot -Recurse -Force -ErrorAction SilentlyContinue
        Remove-Item Env:PYINSTALLER_CONFIG_DIR -ErrorAction SilentlyContinue
    }
    $desktopExePath = New-DesktopExecutable
    Remove-Item -LiteralPath $incompleteMarker -Force
    Stop-Transcript | Out-Null
    $transcriptStarted = $false
    Write-Host "Cai dat hoan tat. Mo file VANBAN_AI.exe tren Desktop: $desktopExePath"
}
catch {
    Write-Host "LOI: $_" -ForegroundColor Red
    if ($transcriptStarted) {
        Stop-Transcript | Out-Null
    }
    exit 1
}
