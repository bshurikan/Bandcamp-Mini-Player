# Build Inno Setup installer (handles paths with apostrophes and parentheses).
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$dist = Join-Path $PSScriptRoot "dist\Beni's Bandcamp Player"
$exe = Join-Path $dist "Beni's Bandcamp Player.exe"
$iss = Join-Path $PSScriptRoot "installer\BeniBandcampPlayer.iss"
$out = Join-Path $PSScriptRoot "dist\installer"

Write-Host "========================================"
Write-Host "Inno Setup - Beni Bandcamp Player"
Write-Host "========================================"
Write-Host ""

if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host "ERROR: PyInstaller dist not found:" -ForegroundColor Red
    Write-Host "  $exe"
    Write-Host ""
    Write-Host "Run Build_Pyinstaller_EXE.bat first."
    Read-Host "Press Enter to close"
    exit 1
}

if (-not (Test-Path -LiteralPath $iss)) {
    Write-Host "ERROR: Missing $iss" -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

$isccCandidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)
$iscc = $isccCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $iscc) {
    $iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
}
if (-not $iscc) {
    Write-Host "ERROR: ISCC.exe not found. Install Inno Setup 6.x." -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

New-Item -ItemType Directory -Force -Path $out | Out-Null
Write-Host "Using ISCC: $iscc"
Write-Host "Compiling:  $iss"
Write-Host ""

& $iscc "/O$out" $iss
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "ERROR: Inno Setup compile failed." -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host ""
Write-Host "Installer build completed successfully!" -ForegroundColor Green
Write-Host "Output: $out"
Get-ChildItem -LiteralPath $out -Filter "BenisBandcampPlayer-Setup-4.0.exe" | ForEach-Object { Write-Host "  $($_.Name)" }
Write-Host ""
Read-Host "Press Enter to close"
