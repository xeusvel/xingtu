param(
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$iscc = Join-Path $root 'tools\inno\app\ISCC.exe'
if (-not (Test-Path -LiteralPath $iscc)) {
    throw "Inno Setup compiler not found at $iscc. Run tools\fetch_innoextract.py and extract vendor\inno\innosetup-6.7.4.exe first."
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'dist\XingTu\XingTu.exe'))) {
    throw "dist\XingTu\XingTu.exe is missing. Run tools\build_app.ps1 first."
}
if (-not (Test-Path -LiteralPath (Join-Path $root '使用说明.txt'))) {
    throw "使用说明.txt is missing."
}
$log = Join-Path $root 'artifacts\iscc_build.log'
New-Item -ItemType Directory -Force (Join-Path $root 'artifacts') | Out-Null
& $iscc '/Q' (Join-Path $root 'packaging\xingtu.iss') 2>&1 | Tee-Object -FilePath $log | Out-Host
if ($LASTEXITCODE -ne 0) {
    throw "ISCC failed with exit code $LASTEXITCODE. See $log"
}
$output = Get-ChildItem (Join-Path $root 'release') -Filter 'XingTu-Setup-*.exe' | Where-Object { $_.Name -notmatch 'Test' } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $output) { throw 'No installer was produced.' }
$hash = Get-FileHash -LiteralPath $output.FullName -Algorithm SHA256
Write-Host ("INSTALLER_OK {0} ({1:N1} MB) sha256={2}" -f $output.FullName, ($output.Length / 1MB), $hash.Hash.ToLower())
