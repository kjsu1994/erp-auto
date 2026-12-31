param(
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"

$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DistDir = Join-Path $RepoDir "dist"
$VenvDir = Join-Path $env:LOCALAPPDATA "IMTPlus\erp_auto_venv"
$PyExe = Join-Path $VenvDir "Scripts\python.exe"
$WorkDir = Join-Path $env:LOCALAPPDATA "IMTPlus\erp_auto_pyinstaller_work"
$LocalOut = Join-Path $WorkDir "out"
$CscExe = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"

if (-not (Test-Path $PyExe)) {
    throw "Python venv not found at $PyExe. Run launch.bat once first to initialize the environment."
}
if (-not (Test-Path $CscExe)) {
    throw ".NET Framework C# compiler not found at $CscExe."
}

# Resolve target version: explicit -Version > latest GitHub release tag > core/version.py
if ([string]::IsNullOrWhiteSpace($Version)) {
    try {
        if (Get-Command gh -ErrorAction SilentlyContinue) {
            $ghTag = (& gh release view --json tagName --jq .tagName 2>$null | Out-String).Trim()
            if ($ghTag) {
                $Version = $ghTag.TrimStart('v', 'V')
            }
        }
    } catch { }
}
if ([string]::IsNullOrWhiteSpace($Version)) {
    $verMatch = Select-String -Path (Join-Path $RepoDir "core\version.py") -Pattern 'APP_VERSION\s*=\s*"([^"]+)"'
    if ($verMatch) {
        $Version = $verMatch.Matches[0].Groups[1].Value
    } else {
        $Version = "1.0.0"
    }
}
$OutputExeName = "정산자동화(외근,출장)_LTS$Version.exe"
Write-Host "[0/5] Target EXE filename: $OutputExeName"

Write-Host "[1/5] Preparing build workspace..."
New-Item -ItemType Directory -Path $DistDir -Force | Out-Null
New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
New-Item -ItemType Directory -Path $LocalOut -Force | Out-Null

Write-Host "[2/5] Building PyInstaller --onedir bundle (fast cached startup, no UPX)..."
$SpecOutDir = Join-Path $LocalOut "imt_erp_settlement"
if (Test-Path $SpecOutDir) { Remove-Item -Path $SpecOutDir -Recurse -Force -ErrorAction SilentlyContinue }

Push-Location $RepoDir
try {
    & $PyExe -c @"
import shutil, time
from pathlib import Path
import PyInstaller.building.api as api
import PyInstaller.__main__ as pyi

def _patient_retry(self, func, *args, max_attempts=60):
    for attempt in range(max_attempts):
        try:
            return func(*args)
        except OSError:
            if attempt + 1 >= max_attempts:
                raise
            time.sleep(0.5)
api.EXE._retry_operation = _patient_retry

pyi.run([
    '--noconfirm',
    '--clean',
    '--onedir',
    '--noconsole',
    '--noupx',
    '--icon', r'$RepoDir\web\static\logo.ico',
    '--name', 'imt_erp_settlement',
    '--distpath', r'$LocalOut',
    '--workpath', r'$WorkDir\build_onedir',
    '--specpath', r'$WorkDir',
    '--collect-all', 'playwright',
    '--collect-all', 'webview',
    '--collect-all', 'pythonnet',
    '--collect-all', 'clr_loader',
    '--hidden-import', 'webview',
    '--hidden-import', 'clr',
    '--hidden-import', 'uvicorn.logging',
    '--hidden-import', 'uvicorn.loops',
    '--hidden-import', 'uvicorn.loops.auto',
    '--hidden-import', 'uvicorn.protocols',
    '--hidden-import', 'uvicorn.protocols.http',
    '--hidden-import', 'uvicorn.protocols.http.auto',
    '--hidden-import', 'uvicorn.protocols.websockets',
    '--hidden-import', 'uvicorn.protocols.websockets.auto',
    '--hidden-import', 'uvicorn.lifespan',
    '--hidden-import', 'uvicorn.lifespan.on',
    '--add-data', r'$RepoDir\config\rules.json;config',
    '--add-data', r'$RepoDir\erp\spread_bridge.js;erp',
    '--add-data', r'$RepoDir\web\static;web\static',
    '--add-data', r'$RepoDir\web\templates;web\templates',
    r'$RepoDir\run.py',
])
"@
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller --onedir build failed." }
} finally {
    Pop-Location
}

Write-Host "[3/5] Compressing --onedir bundle into payload.zip (one-time self-extracting cache)..."
$PayloadZip = Join-Path $WorkDir "payload.zip"
if (Test-Path $PayloadZip) { Remove-Item -Path $PayloadZip -Force }

& $PyExe -c @"
import hashlib, os, zipfile
from pathlib import Path

src_dir = Path(r'$SpecOutDir')
zip_path = Path(r'$PayloadZip')
# Skip dev-only Playwright files (TypeScript definitions, trace viewer UI, recorder UI)
skip_parts = (
    'playwright\\driver\\package\\types\\',
    'playwright\\driver\\package\\lib\\vite\\traceviewer\\',
    'playwright\\driver\\package\\lib\\vite\\recorder\\',
    'playwright\\driver\\package\\lib\\vite\\dashboard\\',
    'playwright\\driver\\package\\lib\\vite\\htmlreport\\',
)
with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for root, dirs, files in os.walk(src_dir):
        for fn in files:
            full = Path(root) / fn
            rel = full.relative_to(src_dir)
            rel_low = str(rel).lower().replace('/', '\\')
            if any(p in rel_low for p in skip_parts):
                continue
            zf.write(full, arcname=str(rel))

h = hashlib.sha256()
with zip_path.open('rb') as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b''):
        h.update(chunk)
digest = h.hexdigest()[:10]
(Path(r'$WorkDir') / 'build_hash.txt').write_text(digest, encoding='ascii')
print(f'PAYLOAD_ZIP_OK: {zip_path.stat().st_size / (1024*1024):.1f} MB, hash={digest}')
"@
if ($LASTEXITCODE -ne 0) { throw "Failed to create payload.zip" }

$BuildHash = (Get-Content (Join-Path $WorkDir "build_hash.txt") -Raw).Trim()
$BuildId = "$Version-$BuildHash"
$BuildInfoCs = Join-Path $WorkDir "BuildInfo.cs"
@"
namespace ImtErpLauncher
{
    internal static class BuildInfo
    {
        public const string BuildId = "$BuildId";
    }
}
"@ | Set-Content -Path $BuildInfoCs -Encoding UTF8

Write-Host "[4/5] Compiling single-EXE cached runtime launcher (buildId=$BuildId)..."
$LauncherCs = Join-Path $RepoDir "launcher\Launcher.cs"
$LauncherOut = Join-Path $LocalOut "imt_launcher.exe"
$IconPath = Join-Path $RepoDir "web\static\logo.ico"

& $CscExe /nologo /target:winexe /platform:x64 /optimize+ `
    /win32icon:"$IconPath" `
    /out:"$LauncherOut" `
    /r:System.dll `
    /r:System.Drawing.dll `
    /r:System.Windows.Forms.dll `
    /r:System.IO.Compression.dll `
    /r:System.IO.Compression.FileSystem.dll `
    /resource:"$PayloadZip,IMT_PAYLOAD.zip" `
    "$LauncherCs" "$BuildInfoCs"
if ($LASTEXITCODE -ne 0) { throw "C# launcher compilation failed." }

# Remove older EXE builds in dist\ so only the latest LTS versioned EXE remains
Get-ChildItem -Path $DistDir -Filter '*.exe' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
$ExePath = Join-Path $DistDir $OutputExeName
Copy-Item -LiteralPath $LauncherOut -Destination $ExePath -Force

Write-Host "[5/5] Verifying built single executable (1st run + cached 2nd run): $ExePath"
$sw1 = [System.Diagnostics.Stopwatch]::StartNew()
$proc1 = Start-Process -FilePath $ExePath -ArgumentList '--check' -Wait -PassThru
$sw1.Stop()
if ($proc1.ExitCode -ne 0) {
    throw "Executable self-check (1st run) failed with exit code $($proc1.ExitCode)"
}

$sw2 = [System.Diagnostics.Stopwatch]::StartNew()
$proc2 = Start-Process -FilePath $ExePath -ArgumentList '--check' -Wait -PassThru
$sw2.Stop()
if ($proc2.ExitCode -ne 0) {
    throw "Executable self-check (cached 2nd run) failed with exit code $($proc2.ExitCode)"
}

$SizeMb = [math]::Round((Get-Item -LiteralPath $ExePath).Length / 1MB, 1)
Write-Host ("BUILD SUCCESS: {0} ({1} MB)" -f $ExePath, $SizeMb)
Write-Host ("Startup --check (1st run extract): {0:F2}s | (2nd+ cached run): {1:F2}s" -f $sw1.Elapsed.TotalSeconds, $sw2.Elapsed.TotalSeconds)
Write-Host "dist\ 폴더의 단일 EXE 파일만 그대로 전달하면 Python 설치나 소스코드 노출 없이 빠르게 실행됩니다."
