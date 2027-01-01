param(
    [switch]$SkipClean
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if ($env:XINGTU_PYTHON) {
    $py = $env:XINGTU_PYTHON
} else {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCommand) {
        throw 'Python 3.12 (64-bit) was not found on PATH. Set XINGTU_PYTHON to python.exe and retry.'
    }
    $py = $pythonCommand.Source
}
$env:PYTHONPATH = (Join-Path $root '.deps')
$argsList = @(
    '-m', 'PyInstaller',
    '--noconfirm',
    '--windowed',
    '--name', 'XingTu',
    '--icon', (Join-Path $root 'assets\xingtu.ico'),
    '--add-data', ((Join-Path $root 'assets') + ';assets'),
    '--collect-all', 'pypdfium2',
    '--collect-all', 'pypdfium2_raw',
    '--collect-all', 'psd_tools',
    '--collect-submodules', 'PIL',
    '--hidden-import', 'PIL._webp',
    '--hidden-import', 'PIL._imaging',
    '--hidden-import', 'xingtu.qa',
    '--hidden-import', 'xingtu.ui.crop_dialog',
    '--hidden-import', 'xingtu.ui.adjust_dialog',
    '--hidden-import', 'xingtu.ui.batch_dialog',
    '--hidden-import', 'xingtu.ui.settings_dialog',
    '--hidden-import', 'xingtu.ui.filmstrip',
    '--hidden-import', 'xingtu.animation',
    '--hidden-import', 'xingtu.associations',
    '--hidden-import', 'xingtu.hdr_formats',
    '--hidden-import', 'xingtu.ui.convert_dialog',
    '--hidden-import', 'xingtu.ui.info_dialog',
    '--hidden-import', 'pillow_heif',
    '--hidden-import', '_pillow_heif',
    '--hidden-import', 'rawpy',
    '--hidden-import', 'resvg_py',
    '--hidden-import', 'cadkit',
    '--collect-all', 'pillow_heif',
    '--collect-all', 'rawpy',
    '--collect-all', 'resvg_py',
    '--collect-all', 'cadkit',
    '--hidden-import', 'OpenImageIO',
    '--collect-all', 'OpenImageIO',
    # pypdfium2 optionally integrates with OpenCV when it happens to be
    # installed; XingTu does not use cv2, so never bundle its ~125 MB runtime.
    '--exclude-module', 'cv2',
    # Likewise exclude optional analysis libraries that a developer machine
    # may have installed; none are XingTu dependencies and PyInstaller would
    # otherwise pull them in via optional imports (~65 MB for scipy).
    '--exclude-module', 'scipy',
    '--exclude-module', 'matplotlib',
    '--exclude-module', 'pandas',
    '--exclude-module', 'sklearn',
    (Join-Path $root 'run_xingtu.py')
)
if (-not $SkipClean) {
    $argsList = @('-m', 'PyInstaller', '--clean') + $argsList[2..($argsList.Length - 1)]
}
& $py @argsList
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# Bundle the optional Explorer thumbnail provider next to the executable.
$shellOut = Join-Path $root 'dist\XingTu\shell_ext'
New-Item -ItemType Directory -Force -Path $shellOut | Out-Null
foreach ($name in @('XingTu.ShellExt.dll', 'install_admin.ps1', 'README.md')) {
    $source = Join-Path $root (Join-Path 'shell_ext' $name)
    if (Test-Path -LiteralPath $source) {
        Copy-Item -LiteralPath $source -Destination (Join-Path $shellOut $name) -Force
    }
}
Write-Host 'BUILD_OK'
