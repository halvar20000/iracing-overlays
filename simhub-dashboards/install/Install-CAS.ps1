<#
    Install-CAS.ps1  —  CAS Community SimHub plugin installer
    - Copies User.CASCommunity.dll into your SimHub program folder
    - Takes the old "SimHub Pro Dash" plugin out (User.SimHubProDash.dll -> .old),
      otherwise SimHub would load both
    - Extracts the dashboards into <SimHub>\DashTemplates (SimHub's program folder)
    Run by double-clicking "Install CAS Plugin.bat" (it launches this, elevating if needed).
    Close SimHub first.
#>
[CmdletBinding()] param([string]$SimHubDir, [switch]$Update)

$ErrorActionPreference = 'Stop'
# any error: show it and wait - the elevated window must not just vanish
trap {
    Write-Host ""
    Write-Host "  ! ERROR: $_" -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}
$root      = Split-Path -Parent $MyInvocation.MyCommand.Path      # ...\install
$repo      = Split-Path -Parent $root                              # ...\simhub-dashboards
$dll       = Join-Path $root 'dist\User.CASCommunity.dll'
$releaseDir= Join-Path $repo 'release'
# driver package (CAS-SimHub-Plugin.zip): DLL next to this script, dashboards in .\dashboards
if (-not (Test-Path $dll) -and (Test-Path (Join-Path $root 'User.CASCommunity.dll'))) {
    $dll = Join-Path $root 'User.CASCommunity.dll'
}
if (Test-Path (Join-Path $root 'dashboards')) { $releaseDir = Join-Path $root 'dashboards' }

function Find-SimHub {
    if ($SimHubDir -and (Test-Path (Join-Path $SimHubDir 'SimHubWPF.exe'))) { return $SimHubDir }
    $cands = @(
        'C:\Program Files (x86)\SimHub',
        'C:\Program Files\SimHub'
    )
    # registry (uninstall entries)
    foreach ($h in 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
                   'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*') {
        try { Get-ItemProperty $h -EA SilentlyContinue |
              Where-Object { $_.DisplayName -like 'SimHub*' -and $_.InstallLocation } |
              ForEach-Object { $cands += $_.InstallLocation } } catch {}
    }
    foreach ($c in $cands) { if ($c -and (Test-Path (Join-Path $c 'SimHubWPF.exe'))) { return $c } }
    return $null
}

Write-Host "== CAS Community SimHub plugin installer ==" -ForegroundColor Cyan

# started by the plugin's "Update now": wait until SimHub is closed
if ($Update -and (Get-Process -Name SimHubWPF -EA SilentlyContinue)) {
    Write-Host ""
    Write-Host "  Bitte SimHub jetzt schliessen (auch unten rechts im Tray)." -ForegroundColor Yellow
    Write-Host "  Please close SimHub now (also from the tray)." -ForegroundColor Yellow
    Write-Host "  Danach geht es von selbst weiter / then it goes on by itself ..."
    $until = (Get-Date).AddMinutes(20)
    while ((Get-Process -Name SimHubWPF -EA SilentlyContinue) -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 500 }
    Start-Sleep -Seconds 1      # the DLL is released a moment after the window is gone
}

if (Get-Process -Name SimHubWPF -EA SilentlyContinue) {
    Write-Host "  ! SimHub is running - close it first, then run this again." -ForegroundColor Red
    Read-Host "Press Enter to close"; exit 1
}

$sh = Find-SimHub
if (-not $sh) {
    Write-Host "  ! Could not locate SimHub. Re-run with:  -SimHubDir 'C:\Path\To\SimHub'" -ForegroundColor Red
    Read-Host "Press Enter to close"; exit 1
}
Write-Host "  SimHub: $sh"

# 1) Dashboards -> <SimHub>\DashTemplates (SimHub reads them from its PROGRAM folder,
#    not from Documents - 0.2.0 put them in Documents and SimHub never listed them)
$dashTpl = Join-Path $sh 'DashTemplates'
$bakDir  = Join-Path $sh 'DashTemplates_CAS_backup'      # outside DashTemplates: not listed
if (-not (Test-Path $dashTpl)) { New-Item -ItemType Directory -Force -Path $dashTpl | Out-Null }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$installed = 0
Get-ChildItem $releaseDir -Filter *.simhubdash | ForEach-Object {
    $name = [IO.Path]::GetFileNameWithoutExtension($_.Name)
    $dest = Join-Path $dashTpl $name
    if (Test-Path $dest) {
        if (-not (Test-Path $bakDir)) { New-Item -ItemType Directory -Force -Path $bakDir | Out-Null }
        $bak = Join-Path $bakDir ("{0}_{1}" -f $name, (Get-Date -f yyyyMMdd_HHmmss))
        Write-Host ("  backing up existing '{0}' -> {1}" -f $name, $bak) -ForegroundColor DarkYellow
        Move-Item $dest $bak
    }
    $zip = [IO.Compression.ZipFile]::OpenRead($_.FullName)
    try {
        foreach ($e in $zip.Entries) {
            if (-not $e.Name) { continue }
            $rel = $e.FullName -replace '/', '\'
            $out = Join-Path $dashTpl $rel
            $dir = Split-Path -Parent $out
            if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
            [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $out, $true)
        }
    } finally { $zip.Dispose() }
    Write-Host "  dashboard installed: $name" -ForegroundColor Green
    $installed++
}
Write-Host "  $installed dashboards in $dashTpl"

# 2) Plugin DLL -> SimHub program folder
if (Test-Path $dll) {
    try {
        Copy-Item $dll (Join-Path $sh 'User.CASCommunity.dll') -Force
        # a DLL from a downloaded zip carries the internet mark - .NET may refuse to load it
        try { Unblock-File (Join-Path $sh 'User.CASCommunity.dll') } catch {}
        Write-Host "  plugin installed: $sh\User.CASCommunity.dll" -ForegroundColor Green
        $old = Join-Path $sh 'User.SimHubProDash.dll'
        if (Test-Path $old) {
            Move-Item $old "$old.old" -Force
            Write-Host "  old 'SimHub Pro Dash' plugin taken out (User.SimHubProDash.dll.old)" -ForegroundColor DarkYellow
        }
    } catch {
        Write-Host "  ! Could not copy the DLL (need admin?). $_" -ForegroundColor Red
        if ($Update) { Read-Host "Press Enter to close"; exit 1 }
    }
} else {
    Write-Host "  (no User.CASCommunity.dll found - skipping plugin copy)" -ForegroundColor DarkYellow
}

if ($Update) {
    Write-Host ""
    Write-Host "  Fertig - SimHub startet wieder / done - SimHub starts again." -ForegroundColor Cyan
    # through explorer: SimHub must not inherit the admin rights of this window
    try { Start-Process explorer.exe -ArgumentList ('"' + (Join-Path $sh 'SimHubWPF.exe') + '"') } catch { Write-Host "  Bitte SimHub selbst starten / please start SimHub yourself." }
    Start-Sleep -Seconds 4
    exit 0
}

Write-Host ""
Write-Host "Done. Next steps:" -ForegroundColor Cyan
Write-Host "  1. Start SimHub. If it asks to enable the 'CAS Community' plugin, click YES."
Write-Host "  2. Dash Studio: the dashboards are named 'CAS ...'. 'CAS Race Control' = overlay"
Write-Host "     (also VR), 'CAS Race Control Screen' = extra display, 'CAS Pedal Arrow' and 'CAS Start Zones' = overlays."
Write-Host "  3. Old dashboards that use 'ProDash...' properties show nothing now - use the CAS ones."
Read-Host "Press Enter to close"
