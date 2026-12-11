$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$logPath = Join-Path $projectRoot "setup.log"

Start-Transcript -Path $logPath -Append | Out-Null

function Find-Python311 {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $previousErrorAction = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $candidate = & $launcher.Source -3.11 -c "import sys; print(sys.executable)" 2>$null
            $candidateExitCode = $LASTEXITCODE
        }
        catch { $candidate = ""; $candidateExitCode = 1 }
        finally { $ErrorActionPreference = $previousErrorAction }
        if ($candidateExitCode -eq 0 -and $candidate) {
            return [string]$candidate
        }
    }

    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand) {
        $previousErrorAction = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $candidate = & $pythonCommand.Source -c "import sys; print(sys.executable if sys.version_info[:2] == (3, 11) else '')" 2>$null
            $candidateExitCode = $LASTEXITCODE
        }
        catch { $candidate = ""; $candidateExitCode = 1 }
        finally { $ErrorActionPreference = $previousErrorAction }
        if ($candidateExitCode -eq 0 -and $candidate) {
            return [string]$candidate
        }
    }

    $knownPath = Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"
    if (Test-Path -LiteralPath $knownPath) {
        return $knownPath
    }
    return $null
}

function Install-WingetPackage([string]$PackageId) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "Khong tim thay winget. Cai ung dung can thiet thu cong: $PackageId"
    }
    & $winget.Source install --exact --id $PackageId --source winget --silent `
        --accept-package-agreements --accept-source-agreements 2>&1 | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw "winget khong cai duoc $PackageId (ma loi $LASTEXITCODE)."
    }
}

function Install-Python311 {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "Chua co Python 3.11; dang tu cai qua winget..."
        & $winget.Source install --exact --id "Python.Python.3.11" --source winget --silent `
            --accept-package-agreements --accept-source-agreements 2>&1 | Out-Host
        $wingetExitCode = $LASTEXITCODE
        if ($wingetExitCode -eq 0) {
            for ($attempt = 0; $attempt -lt 20; $attempt++) {
                $installed = Find-Python311
                if ($installed) {
                    return $installed
                }
                Start-Sleep -Seconds 1
            }
        }
        else {
            Write-Host "winget khong cai duoc Python; chuyen sang bo cai Python chinh thuc."
        }
    }

    $installerPath = Join-Path $env:TEMP "python-3.11.9-amd64.exe"
    $installDirectory = Join-Path $env:LOCALAPPDATA "Programs\Python\Python311"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try {
        Write-Host "Dang tai bo cai Python 3.11 x64 tu python.org..."
        Invoke-WebRequest `
            -Uri "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" `
            -OutFile $installerPath `
            -UseBasicParsing
        & $installerPath /quiet "InstallAllUsers=0" "PrependPath=0" `
            "Include_launcher=1" "Include_test=0" "TargetDir=$installDirectory"
        if ($LASTEXITCODE -notin @(0, 3010)) {
            throw "Bo cai Python that bai (ma loi $LASTEXITCODE)."
        }
    }
    finally {
        Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
    }

    $installed = Find-Python311
    if (-not $installed) {
        throw "Khong tim thay Python 3.11 sau khi cai dat tu winget va python.org."
    }
    return $installed
}

function Test-Tesseract {
    $knownPath = "C:\Program Files\Tesseract-OCR\tesseract.exe"
    return [bool]((Get-Command tesseract.exe -ErrorAction SilentlyContinue) -or
        (Test-Path -LiteralPath $knownPath))
}

function Test-LibreOffice {
    $knownPaths = @(
        "C:\Program Files\LibreOffice\program\soffice.exe",
        "C:\Program Files (x86)\LibreOffice\program\soffice.exe"
    )
    if (Get-Command soffice.exe -ErrorAction SilentlyContinue) {
        return $true
    }
    foreach ($path in $knownPaths) {
        if (Test-Path -LiteralPath $path) {
            return $true
        }
    }
    return $false
}

try {
    Write-Host "1/6 - Kiem tra mo hinh OCR di kem..."
    $requiredModels = @(
        "models\paddleocr\PP-DocLayout_plus-L_infer\inference.pdiparams",
        "models\paddleocr\PP-OCRv5_mobile_det\inference.pdiparams",
        "models\paddleocr\latin_PP-OCRv5_mobile_rec\inference.pdiparams",
        "models\vietocr\vgg_seq2seq.pth"
    )
    foreach ($relativePath in $requiredModels) {
        if (-not (Test-Path -LiteralPath (Join-Path $projectRoot $relativePath))) {
            throw "Thieu mo hinh OCR: $relativePath. Hay sao chep day du thu muc VANBAN_AI."
        }
    }

    Write-Host "2/6 - Tim Python 3.11..."
    $pythonExe = Find-Python311
    if (-not $pythonExe) {
        $pythonExe = Install-Python311
    }
    Write-Host "Python: $pythonExe"

    if (-not (Test-Path -LiteralPath $venvPython)) {
        & $pythonExe -m venv (Join-Path $projectRoot ".venv")
        if ($LASTEXITCODE -ne 0) {
            throw "Khong tao duoc moi truong Python rieng .venv."
        }
    }
    if (-not (Test-Path -LiteralPath $venvPython)) {
        throw "Khong tim thay Python sau khi tao moi truong .venv."
    }
    $venvVersion = & $venvPython -c "import sys; print('.'.join(map(str, sys.version_info[:2])))"
    if ($LASTEXITCODE -ne 0 -or $venvVersion -ne "3.11") {
        throw "Moi truong .venv can Python 3.11; hay xoa rieng thu muc .venv va chay lai bo cai."
    }

    Write-Host "3/6 - Cai cac thu vien Python..."
    & $venvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "Khong cap nhat duoc pip."
    }
    & $venvPython -m pip install -r (Join-Path $PSScriptRoot "requirements-windows.txt")
    if ($LASTEXITCODE -ne 0) {
        throw "Cai thu vien that bai. Kiem tra ket noi Internet va setup.log."
    }

    Write-Host "4/6 - Cai Tesseract, du lieu tieng Viet va LibreOffice..."
    if (-not (Test-Tesseract)) {
        Install-WingetPackage "UB-Mannheim.TesseractOCR"
    }
    if (-not (Test-LibreOffice)) {
        Install-WingetPackage "TheDocumentFoundation.LibreOffice"
    }
    if (-not (Test-Tesseract)) {
        throw "Khong tim thay Tesseract sau khi cai dat."
    }
    if (-not (Test-LibreOffice)) {
        throw "Khong tim thay LibreOffice sau khi cai dat."
    }

    $tessdataDirectory = Join-Path $projectRoot "ocr_tessdata"
    $vietnameseData = Join-Path $tessdataDirectory "vie.traineddata"
    New-Item -ItemType Directory -Path $tessdataDirectory -Force | Out-Null
    if (-not (Test-Path -LiteralPath $vietnameseData) -or
        (Get-Item -LiteralPath $vietnameseData).Length -lt 1000000) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest `
            -Uri "https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/main/vie.traineddata" `
            -OutFile $vietnameseData `
            -UseBasicParsing
    }
    if ((Get-Item -LiteralPath $vietnameseData).Length -lt 1000000) {
        throw "Du lieu nhan dang tieng Viet vie.traineddata bi thieu hoac hong."
    }

    Write-Host "5/6 - Kiem tra thu vien va chuong trinh OCR..."
    & $venvPython -c "import yaml, rapidfuzz, pymupdf, PIL, pillow_heif, numpy, pytesseract, paddle, paddlex, paddleocr, torch, docx, openpyxl"
    if ($LASTEXITCODE -ne 0) {
        throw "Mot hoac nhieu thu vien Python chua san sang."
    }
    & $venvPython (Join-Path $projectRoot "OCR.py") --help | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "OCR.py khong khoi dong duoc voi moi truong vua cai."
    }

    Write-Host "6/6 - Tao VANBAN_AI.exe tren Desktop..."
    & $venvPython (Join-Path $PSScriptRoot "install_desktop_launcher.py") `
        --project-root $projectRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Khong tao duoc ung dung VANBAN_AI.exe tren Desktop."
    }
    Write-Host "Hoan tat. Mo VANBAN_AI.exe tren Desktop."
}
catch {
    Write-Host "LOI: $_" -ForegroundColor Red
    Stop-Transcript | Out-Null
    exit 1
}

Stop-Transcript | Out-Null
exit 0
