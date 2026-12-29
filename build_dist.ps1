param(
    [string]$Version = ""
)

$ErrorActionPreference = 'Stop'

$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvDir = Join-Path $env:LOCALAPPDATA 'IMTPlus\erp_auto_venv'
$PyExe   = Join-Path $VenvDir 'Scripts\python.exe'
$PipExe  = Join-Path $VenvDir 'Scripts\pip.exe'
$WorkDir = Join-Path $env:LOCALAPPDATA 'IMTPlus\erp_auto_pyinstaller_work'
$DistDir = Join-Path $RepoDir 'dist'

function Resolve-ReleaseVersion([string]$Override) {
    $raw = if ($Override) { $Override.Trim() } else { '' }
    if (-not $raw) {
        $verPy = Join-Path $RepoDir 'core\version.py'
        $codeVer = ''
        if (Test-Path $verPy) {
            $m = Select-String -Path $verPy -Pattern 'APP_VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
            if ($m) { $codeVer = $m.Matches[0].Groups[1].Value.Trim() }
        }
        $ghVer = ''
        try {
            Push-Location $RepoDir
            $ghTag = (& gh release list --limit 1 --json tagName -q '.[0].tagName' 2>$null | Select-Object -First 1)
            if ($ghTag) { $ghVer = ($ghTag.Trim() -replace '^[vV]', '') }
        } catch {} finally { Pop-Location }

        if ($codeVer -and $ghVer) {
            try {
                if ([version]$codeVer -ge [version]$ghVer) { $raw = $codeVer } else { $raw = $ghVer }
            } catch {
                $raw = $codeVer
            }
        } elseif ($ghVer) {
            $raw = $ghVer
        } elseif ($codeVer) {
            $raw = $codeVer
        }
    }
    if (-not $raw) {
        try {
            Push-Location $RepoDir
            $gitTag = (& git describe --tags --abbrev=0 2>$null | Select-Object -First 1)
            if ($gitTag) { $raw = $gitTag.Trim() }
        } catch {} finally { Pop-Location }
    }
    if (-not $raw) { $raw = '1.5.0' }
    return ($raw -replace '^[vV]', '')
}

$CleanVer = Resolve-ReleaseVersion $Version
$OutputExeName = "정산자동화(외근,출장)_LTS${CleanVer}.exe"
Write-Host "[0/4] Target EXE filename: $OutputExeName"

if (-not (Test-Path $PyExe)) {
    Write-Host '[1/4] Creating Python virtual environment...'
    python -m venv $VenvDir
    & $PipExe install -r (Join-Path $RepoDir 'requirements.txt')
}

Write-Host '[2/4] Ensuring PyInstaller and pywebview are installed...'
$PyInstallerExe = Join-Path $VenvDir 'Scripts\pyinstaller.exe'
if (-not (Test-Path $PyInstallerExe)) {
    & $PipExe install pyinstaller -q
}
& $PyExe -c "import webview, clr" 2>$null
if ($LASTEXITCODE -ne 0) {
    & $PipExe install pywebview -q
}

Write-Host '[3/4] Building standalone EXE into dist\ (no .py source exposed)...'
$LocalOut = Join-Path $WorkDir 'out'
if (Test-Path $WorkDir) { Remove-Item -LiteralPath $WorkDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $WorkDir, $LocalOut, $DistDir | Out-Null

Push-Location $RepoDir
try {
    $built = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $cleanArgs = @()
        if ($attempt -eq 1) { $cleanArgs = @('--clean') }
        & $PyExe -m PyInstaller `
            --noconfirm `
            @cleanArgs `
            --onefile `
            --noconsole `
            --icon "$RepoDir\web\static\logo.ico" `
            --name "imt_erp_settlement" `
            --distpath "$LocalOut" `
            --workpath "$WorkDir\build" `
            --specpath "$WorkDir" `
            --collect-all playwright `
            --collect-all webview `
            --collect-all pythonnet `
            --collect-all clr_loader `
            --hidden-import webview `
            --hidden-import clr `
            --hidden-import uvicorn.logging `
            --hidden-import uvicorn.loops `
            --hidden-import uvicorn.loops.auto `
            --hidden-import uvicorn.protocols `
            --hidden-import uvicorn.protocols.http `
            --hidden-import uvicorn.protocols.http.auto `
            --hidden-import uvicorn.protocols.websockets `
            --hidden-import uvicorn.protocols.websockets.auto `
            --hidden-import uvicorn.lifespan `
            --hidden-import uvicorn.lifespan.on `
            --add-data "$RepoDir\config\rules.json;config" `
            --add-data "$RepoDir\erp\spread_bridge.js;erp" `
            --add-data "$RepoDir\web\static;web\static" `
            --add-data "$RepoDir\web\templates;web\templates" `
            "$RepoDir\run.py"
        if ($LASTEXITCODE -eq 0) {
            $built = $true
            break
        }
        Write-Host "PyInstaller attempt $attempt failed (likely transient antivirus scan lock); retrying in 4s..."
        Start-Sleep -Seconds 4
    }
    if (-not $built) { throw "PyInstaller build failed." }
} finally {
    Pop-Location
}

# Remove older EXE builds in dist\ so only the latest LTS versioned EXE remains
Get-ChildItem -Path $DistDir -Filter '*.exe' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
$ExePath = Join-Path $DistDir $OutputExeName
Copy-Item -LiteralPath (Join-Path $LocalOut 'imt_erp_settlement.exe') -Destination $ExePath -Force

Write-Host "[4/4] Verifying built executable: $ExePath"
$proc = Start-Process -FilePath $ExePath -ArgumentList '--check' -Wait -PassThru
if ($proc.ExitCode -ne 0) {
    throw "Executable self-check failed with exit code $($proc.ExitCode)"
}

$SizeMb = [math]::Round((Get-Item -LiteralPath $ExePath).Length / 1MB, 1)
Write-Host "BUILD SUCCESS: $ExePath ($SizeMb MB)"
Write-Host "dist\ 폴더만 그대로 전달하면 Python 설치나 소스코드 노출 없이 바로 실행됩니다."
