# Build XingTu's Explorer thumbnail handler with the .NET Framework 4.8 C# 5 compiler.
# No Visual Studio, no NuGet, no network: only csc.exe that ships with Windows.
#
#   pwsh -NoProfile -File shell_ext\build.ps1
#   pwsh -NoProfile -File shell_ext\build.ps1 -Clean
#
# Outputs (shell_ext\bin):
#   XingTu.ShellExt.dll      the COM thumbnail provider (AnyCPU, .NET Framework 4.8)
#   XingTu.DirectProbe.exe   registry-free test harness (calls the provider in-process)
#   XingTu.ShellProbe.exe    IShellItemImageFactory probe (what Explorer's views use)
param([switch]$Clean)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$src = Join-Path $root 'src'
$bin = Join-Path $root 'bin'

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path -LiteralPath $csc)) {
    throw "csc.exe (.NET Framework 4.x) not found under $env:WINDIR\Microsoft.NET"
}

New-Item -ItemType Directory -Force -Path $bin | Out-Null
$dll = Join-Path $bin 'XingTu.ShellExt.dll'
$direct = Join-Path $bin 'XingTu.DirectProbe.exe'
$probe = Join-Path $bin 'XingTu.ShellProbe.exe'

if ($Clean) {
    foreach ($f in @($dll, $direct, $probe)) {
        if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f -Force }
    }
}

function Invoke-Csc([string[]]$Arguments) {
    & $csc @Arguments
    if ($LASTEXITCODE -ne 0) { throw "csc failed with exit code $LASTEXITCODE" }
}

Write-Host "[1/3] XingTu.ShellExt.dll"
Invoke-Csc @(
    '/nologo', '/target:library', '/platform:anycpu', '/optimize+', '/warn:4',
    "/out:$dll", '/r:System.Drawing.dll',
    (Join-Path $src 'XingTu.ShellExt.cs')
)

Write-Host "[2/3] XingTu.DirectProbe.exe"
Invoke-Csc @(
    '/nologo', '/target:exe', '/platform:anycpu', '/optimize+',
    "/out:$direct", "/r:$dll", '/r:System.Drawing.dll',
    (Join-Path $src 'DirectProbe.cs')
)

Write-Host "[3/3] XingTu.ShellProbe.exe"
Invoke-Csc @(
    '/nologo', '/target:exe', '/platform:anycpu', '/optimize+',
    "/out:$probe", '/r:System.Drawing.dll',
    (Join-Path $src 'ShellProbe.cs')
)

foreach ($f in @($dll, $direct, $probe)) {
    $item = Get-Item -LiteralPath $f
    $hash = (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash.Substring(0, 16)
    Write-Host ("  {0}  {1} bytes  sha256:{2}..." -f $item.Name, $item.Length, $hash)
}
Write-Host "built with $csc"
