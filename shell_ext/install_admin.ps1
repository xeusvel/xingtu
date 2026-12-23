# 星图 · 资源管理器缩略图扩展安装/卸载（需要管理员权限）
#
# Windows 的缩略图宿主程序会忽略仅写在 HKCU 下的 InprocServer32，所以本脚本必须
# 在提升后的 PowerShell 中运行，把处理程序写到 HKLM\Software\Classes。
# 只注册星图自己的 ProgID（XingTu.PSD / XingTu.AI / XingTu.PDF）以及 .psd/.ai/.pdf
# 的缩略图槽位；不会改默认打开方式。安装前会把即将写入的已有值存成 .reg 备份。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File install_admin.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File install_admin.ps1 -Uninstall
#   powershell -NoProfile -ExecutionPolicy Bypass -File install_admin.ps1 -DryRun
param(
    [switch]$Uninstall,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$guid = '{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}'
$iid = '{e357fccd-a995-4576-b01f-234630154e96}'
$dotnetCategory = '{62C8FE65-4EBB-45E7-B440-6E39B2CDBF29}'
$handlerType = 'XingTu.ShellExt.ThumbnailProvider'
$handlerAssembly = 'XingTu.ShellExt, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null'
$server = 'C:\Windows\System32\mscoree.dll'
$outputRoot = $PSScriptRoot
$dll = Join-Path $outputRoot 'XingTu.ShellExt.dll'
if (-not (Test-Path -LiteralPath $dll)) {
    $alt = Join-Path $outputRoot 'bin\XingTu.ShellExt.dll'
    if (Test-Path -LiteralPath $alt) { $dll = $alt }
}
$backupRoot = Join-Path $env:LOCALAPPDATA 'XingTu\shell_ext'
$statePath = Join-Path $backupRoot 'admin_installed.json'
$progids = @(
    @{ ProgId = 'XingTu.PSD'; Ext = '.psd'; Clsid = '{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}' },
    @{ ProgId = 'XingTu.AI'; Ext = '.ai'; Clsid = '{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}' },
    @{ ProgId = 'XingTu.PDF'; Ext = '.pdf'; Clsid = '{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}' }
)
$script:addedKeys = @()
$script:changedValues = @()

function Test-IsAdmin {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

function Get-RegValue([string]$Path, [string]$Name = '(default)') {
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return $null }
        $item = Get-ItemProperty -LiteralPath $Path -ErrorAction Stop
        if ($Name -eq '(default)') { return [string]$item.'(default)' }
        return [string]$item.$Name
    } catch { return $null }
}

function Set-RegDefault([string]$Path, [string]$Value, [string]$NewKeyNote = '') {
    if (-not (Test-Path -LiteralPath $Path)) {
        if ($DryRun) { Write-Host "  [dry-run] create $Path"; return }
        New-Item -Path $Path -Force | Out-Null
        $script:addedKeys += $Path
    } else {
        $existing = Get-RegValue $Path
        if ($existing -and $existing -ne $Value) {
            $script:changedValues += @{ Path = $Path; Old = $existing; New = $Value; Note = $NewKeyNote }
        }
    }
    if ($DryRun) { Write-Host "  [dry-run] $Path = $Value"; return }
    Set-ItemProperty -LiteralPath $Path -Name '(default)' -Value $Value -ErrorAction Stop
}

function Set-RegString([string]$Path, [string]$Name, [string]$Value) {
    if (-not (Test-Path -LiteralPath $Path)) {
        if ($DryRun) { Write-Host "  [dry-run] create $Path"; return }
        New-Item -Path $Path -Force | Out-Null
        if ($script:addedKeys -notcontains $Path) { $script:addedKeys += $Path }
    }
    if ($DryRun) { Write-Host "  [dry-run] $Path\$Name = $Value"; return }
    New-ItemProperty -LiteralPath $Path -Name $Name -Value $Value -PropertyType String -Force -ErrorAction Stop | Out-Null
}

function Remove-KeyIfEmpty([string]$Path) {
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return }
        $children = @(Get-ChildItem -LiteralPath $Path -ErrorAction SilentlyContinue)
        $props = @((Get-ItemProperty -LiteralPath $Path -ErrorAction SilentlyContinue).PSObject.Properties | Where-Object { $_.Name -notmatch '^PS' })
        if ($children.Count -eq 0 -and $props.Count -eq 0) {
            Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
        }
    } catch { }
}

function Backup-Key([string]$KeyPath, [string]$Tag) {
    if ($DryRun) { return }
    try {
        if (-not (Test-Path -LiteralPath $KeyPath)) { return }
        $dir = Join-Path $backupRoot ('admin-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        $file = Join-Path $dir ($Tag + '.reg')
        $regPath = $KeyPath -replace '^HKLM:', 'HKEY_LOCAL_MACHINE'
        & reg.exe export $regPath $file /y | Out-Null
    } catch { }
}

function Install-Handler {
    if (-not (Test-Path -LiteralPath $dll)) {
        throw "找不到 XingTu.ShellExt.dll：$dll。请把 shell_ext 文件夹和 XingTu.exe 放在同一层。"
    }
    $dllFull = (Resolve-Path -LiteralPath $dll).Path
    $codebase = ([Uri]$dllFull).AbsoluteUri
    $classes = 'HKLM:\Software\Classes'
    $clsidKey = Join-Path $classes "CLSID\$guid"
    $inproc = Join-Path $clsidKey 'InprocServer32'
    $hpid = Join-Path $classes $handlerType
    Write-Host "星图 · 资源管理器缩略图扩展"
    Write-Host "  DLL: $dllFull"
    if ($DryRun) { Write-Host '  [dry-run] 以下只预演，不会写注册表' }
    if (-not $DryRun) {
        New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
        Backup-Key $clsidKey 'clsid'
        Backup-Key $hpid 'handler-progid'
        foreach ($p in $progids) {
            Backup-Key (Join-Path $classes "$($p.ProgId)\ShellEx\$iid") ("progid-" + $p.ProgId)
            Backup-Key (Join-Path $classes "$($p.Ext)\ShellEx\$iid") ("ext-" + $p.Ext)
            Backup-Key (Join-Path $classes "SystemFileAssociations\$($p.Ext)\ShellEx\$iid") ("sfa-" + $p.Ext)
        }
    }

    # 1) COM class (HKLM; required by the thumbnail extraction host)
    if ($DryRun) { Write-Host "  [dry-run] create $clsidKey" } else { New-Item -Path $clsidKey -Force | Out-Null }
    Set-RegDefault $clsidKey '星图资源管理器缩略图处理程序'
    Set-RegString $inproc '' $server
    Set-RegString $inproc 'ThreadingModel' 'Both'
    Set-RegString $inproc 'Class' $handlerType
    Set-RegString $inproc 'Assembly' $handlerAssembly
    Set-RegString $inproc 'RuntimeVersion' 'v4.0.30319'
    Set-RegString $inproc 'CodeBase' $codebase
    Set-RegDefault (Join-Path $clsidKey 'ProgId') $handlerType
    if ($DryRun) { Write-Host "  [dry-run] create $clsidKey\Implemented Categories\$dotnetCategory" } else { New-Item -Path (Join-Path $clsidKey "Implemented Categories\$dotnetCategory") -Force | Out-Null }
    Set-RegString $hpid '' '星图资源管理器缩略图处理程序（PSD/AI/PDF）'
    Set-RegString (Join-Path $hpid 'CLSID') '' $guid

    # 2) Handler slots.  Thumbnail handlers are looked up through the effective
    #    file association's ProgID.  After the user confirms 星图 as the default
    #    app, XingTu.PSD / XingTu.AI / XingTu.PDF are the effective ProgIDs.
    $created = @()
    foreach ($p in $progids) {
        $ours = Join-Path $classes "$($p.ProgId)\ShellEx\$iid"
        $existing = Get-RegValue $ours
        if ($existing -and $existing -ne $guid) {
            Write-Host "  保留现有处理程序：$($p.ProgId) -> $existing（不覆盖）"
        } else {
            Set-RegDefault $ours $guid
            $created += $ours
        }
    }
    foreach ($ext in @('.psd', '.ai', '.pdf')) {
        foreach ($base in @((Join-Path $classes $ext), (Join-Path $classes "SystemFileAssociations\$ext"))) {
            $slot = Join-Path $base "ShellEx\$iid"
            $existing = Get-RegValue $slot
            if ($existing -and $existing -ne $guid) {
                Write-Host "  保留现有处理程序：$slot -> $existing（不覆盖）"
            } else {
                Set-RegDefault $slot $guid
                $created += $slot
            }
        }
    }
    if (-not $DryRun) {
        $state = @{
            installed_at = (Get-Date).ToString('o')
            dll = $dllFull
            clsid = $guid
            created = @($script:addedKeys + $created | Select-Object -Unique)
            previous_values = @($script:changedValues)
        }
        $state | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $statePath -Encoding UTF8
        try { & ie4uinit.exe -show 2>$null | Out-Null } catch { }
    }
    Write-Host ''
    if ($DryRun) { Write-Host '[dry-run] 预演完成，没有改注册表。' }
    else {
        Write-Host '已启用资源管理器缩略图（PSD / AI / PDF）。'
        Write-Host '提示：先在系统“默认应用”里把星图设为默认，再重新打开资源管理器文件夹；'
        Write-Host '      旧缩略图可能被 Windows 缓存，必要时重启资源管理器或清除缩略图缓存。'
    }
}

function Uninstall-Handler {
    $classes = 'HKLM:\Software\Classes'
    $clsidKey = Join-Path $classes "CLSID\$guid"
    $hpid = Join-Path $classes $handlerType
    $paths = @()
    if (Test-Path -LiteralPath $statePath) {
        try {
            $state = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
            $paths = @($state.created)
        } catch { $paths = @() }
    }
    foreach ($p in $progids) {
        $paths += (Join-Path $classes "$($p.ProgId)\ShellEx\$iid")
        $paths += (Join-Path $classes "$($p.Ext)\ShellEx\$iid")
        $paths += (Join-Path $classes "SystemFileAssociations\$($p.Ext)\ShellEx\$iid")
    }
    foreach ($path in ($paths | Select-Object -Unique)) {
        $val = Get-RegValue $path
        if ($val -eq $guid) {
            if ($DryRun) { Write-Host "  [dry-run] remove $path" }
            else {
                try {
                    Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
                    Remove-KeyIfEmpty (Split-Path -Parent $path)
                } catch { Write-Host "  跳过（无法删除）：$path" }
            }
        }
    }
    foreach ($path in @($hpid, $clsidKey)) {
        if (Test-Path -LiteralPath $path) {
            if ($DryRun) { Write-Host "  [dry-run] remove $path" }
            else { try { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop } catch { } }
        }
    }
    if (-not $DryRun -and (Test-Path -LiteralPath $statePath)) {
        Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
        try { & ie4uinit.exe -show 2>$null | Out-Null } catch { }
    }
    if ($DryRun) { Write-Host '[dry-run] 预演完成，没有改注册表。' }
    else { Write-Host '已移除星图资源管理器缩略图扩展。文件关联本身不受影响。' }
}

if (-not $DryRun -and -not (Test-IsAdmin)) {
    Write-Host '需要管理员权限：请通过右上角“设置”里的“资源管理器缩略图 → 启用”，'
    Write-Host '或右键本脚本选择“以管理员身份运行”。'
    exit 5
}

try {
    if ($Uninstall) { Uninstall-Handler } else { Install-Handler }
    exit 0
} catch {
    Write-Host ('失败：' + $_.Exception.Message)
    exit 1
}
