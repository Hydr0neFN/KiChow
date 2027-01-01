# Clicks through KiChow-Setup.exe as a user does, and takes a picture of each page, of Settings > Apps and of the removal.
# For a throw-away Windows (CI) only.
param([Parameter(Mandatory)][string]$Setup, [string]$Out = 'look', [string]$Old = '')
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
Add-Type -Namespace K -Name W -MemberDefinition @'
public delegate bool P(IntPtr h, IntPtr l);
[DllImport("user32.dll")] public static extern bool EnumWindows(P p, IntPtr l);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n);
[DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr w, P p, IntPtr l);
[DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr h);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h, System.Text.StringBuilder s, int n);
[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
public static string Text(IntPtr h) { var s = new System.Text.StringBuilder(300); GetWindowText(h, s, 300); return s.ToString(); }
public static System.Collections.Generic.List<IntPtr> Top() { var r = new System.Collections.Generic.List<IntPtr>(); EnumWindows((h, l) => { if (IsWindowVisible(h)) r.Add(h); return true; }, IntPtr.Zero); return r; }
public static System.Collections.Generic.List<IntPtr> Buttons(IntPtr w) { var r = new System.Collections.Generic.List<IntPtr>(); EnumChildWindows(w, (h, l) => { var c = new System.Text.StringBuilder(50); GetClassName(h, c, 50); if (c.ToString() == "Button" && IsWindowVisible(h) && IsWindowEnabled(h)) r.Add(h); return true; }, IntPtr.Zero); return r; }
'@
function Win($like) { [K.W]::Top() | Where-Object { [K.W]::Text($_) -like $like } | Select-Object -First 1 }   # a message box lies above its window: first
function Buttons($w) { [K.W]::Buttons($w) | ForEach-Object { [pscustomobject]@{ H = $_; Name = [K.W]::Text($_).Replace('&', '') } } }
function Press($w, $like) {
    $b = Buttons $w | Where-Object { $_.Name -like $like } | Select-Object -First 1
    if (-not $b) { return $false }
    [K.W]::PostMessage($b.H, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)    # BM_CLICK
}
function Walk($title, $prefix) {
    $end = (Get-Date).AddSeconds(300); $last = ''
    while ((Get-Date) -lt $end) {
        Start-Sleep 2
        $w = Win $title; if (-not $w) { if ($last) { return $true }; continue }
        $names = (Buttons $w | ForEach-Object { $_.Name }) -join ' | '
        $new = $names -ne $last; $last = $names
        if ($new) { Write-Host "  $prefix : $names"; Shot $prefix }
        foreach ($b in 'Finish', 'Next*', 'I Agree', 'Install', 'Update', 'Repair', 'Uninstall', 'OK', 'Yes', 'Close') { if (Press $w $b) { break } }
    }
    $false
}
Start-Process $Setup
$ok = Walk 'KiChow*Setup*' 'setup'
Write-Host "setup clicked through: $ok"; Start-Sleep 12; Shot 'after-setup'
Start-Process 'ms-settings:appsfeatures'; Start-Sleep 10
try {   # the list filtered for KiChow, as a user types it
    $s = $A::RootElement.FindAll($T::Descendants, [Windows.Automation.PropertyCondition]::new($A::ControlTypeProperty, [Windows.Automation.ControlType]::Edit)) | Where-Object { $_.Current.Name -like '*Search*apps*' } | Select-Object -First 1
    $s.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).SetValue('KiChow'); Start-Sleep 4
} catch { Write-Host "the search field was not found: $_" }
Shot 'settings-apps'
$e = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' | Where-Object { $_.DisplayName -like 'KiChow*' }
if (-not $e) { Write-Host 'FAIL no entry after the click-through'; exit 1 }
if ($Old) {   # the same PC with an older version: one click updates it
    Start-Process cmd "/c $($e.QuietUninstallString)" -Wait; while (Test-Path $e.InstallLocation) { Start-Sleep 1 }; Start-Sleep 3
    Invoke-WebRequest "https://github.com/Hydr0neFN/KiChow/releases/download/v$Old/KiChow-Setup.exe" -OutFile "$env:RUNNER_TEMP\old.exe"
    Start-Process "$env:RUNNER_TEMP\old.exe" '/S' -Wait
    Start-Process $Setup; $ok = (Walk 'KiChow*Setup*' 'update') -and $ok
    Start-Process $Setup; $ok = (Walk 'KiChow*Setup*' 'again') -and $ok
}
Start-Process ($e.UninstallString.Trim('"'))
$un = Walk 'KiChow*Uninstall*' 'remove'
Write-Host "removal clicked through: $un"; Start-Sleep 5; Shot 'after-removal'
$left = Test-Path $e.InstallLocation
Write-Host "program folder left: $left"
if (-not ($ok -and $un) -or $left) { Write-Host 'FAIL'; exit 1 }
