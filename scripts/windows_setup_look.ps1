# Clicks through KiChow-Setup.exe as a user does, and takes a picture of each page, of Settings > Apps and of the removal.
# For a throw-away Windows (CI) only.
param([Parameter(Mandatory)][string]$Setup, [string]$Out = 'look')
$ErrorActionPreference = 'Stop'
if (-not $env:CI) { throw 'This script installs and removes KiChow for the current user: run it in CI or a virtual machine.' }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes
New-Item -ItemType Directory -Force $Out | Out-Null
$script:n = 0
function Shot($name) {
    $b = [Windows.Forms.SystemInformation]::VirtualScreen
    $i = [Drawing.Bitmap]::new($b.Width, $b.Height); $g = [Drawing.Graphics]::FromImage($i)
    $g.CopyFromScreen($b.Location, [Drawing.Point]::Empty, $b.Size)
    $script:n++; $i.Save((Join-Path (Resolve-Path $Out) ('{0:d2}-{1}.png' -f $script:n, $name))); $g.Dispose(); $i.Dispose()
}
$A = [Windows.Automation.AutomationElement]; $T = [Windows.Automation.TreeScope]
function Win($like) { $A::RootElement.FindAll($T::Children, [Windows.Automation.Condition]::TrueCondition) | Where-Object { $_.Current.Name -like $like } | Select-Object -First 1 }
function Buttons($w) { $w.FindAll($T::Descendants, [Windows.Automation.PropertyCondition]::new($A::ControlTypeProperty, [Windows.Automation.ControlType]::Button)) | Where-Object { $_.Current.IsEnabled } }
function Press($w, $like) {
    $b = Buttons $w | Where-Object { $_.Current.Name -like $like } | Select-Object -First 1
    if (-not $b) { return $false }
    $b.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke(); $true
}
function Walk($title, $prefix) {
    $end = (Get-Date).AddSeconds(240); $last = ''
    while ((Get-Date) -lt $end) {
        Start-Sleep 2
        $w = Win $title; if (-not $w) { if ($last) { return $true }; continue }
        $names = (Buttons $w | ForEach-Object { $_.Current.Name }) -join ' | '
        if ($names -ne $last) { Write-Host "  $prefix : $names" }
        $last = $names
        if ($names -match 'Finish|Close(?! )' -and $names -notmatch 'Next|Install|Uninstall') { Shot "$prefix-end"; $null = (Press $w '*Finish*') -or (Press $w 'Close'); continue }
        foreach ($b in '*Next*', '*Agree*', 'Install', '&Install', 'Uninstall', '&Uninstall', 'OK') {
            if ((Buttons $w | Where-Object { $_.Current.Name -like $b })) { Shot "$prefix-page"; $null = Press $w $b; break }
        }
    }
    $false
}
Start-Process $Setup
$ok = Walk 'KiChow*Setup*' 'setup'
Write-Host "setup clicked through: $ok"; Start-Sleep 12; Shot 'after-setup'
Start-Process 'ms-settings:appsfeatures'; Start-Sleep 12; Shot 'settings-apps'
$e = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' | Where-Object { $_.DisplayName -like 'KiChow*' }
if (-not $e) { Write-Host 'FAIL no entry after the click-through'; exit 1 }
Start-Process ($e.UninstallString.Trim('"'))
$un = Walk 'KiChow*Uninstall*' 'remove'
Write-Host "removal clicked through: $un"; Start-Sleep 5; Shot 'after-removal'
$left = Test-Path $e.InstallLocation
Write-Host "program folder left: $left"
if (-not ($ok -and $un) -or $left) { Write-Host 'FAIL'; exit 1 }
