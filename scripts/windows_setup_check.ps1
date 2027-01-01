# Installs Setup.exe, looks at what Windows shows, uses KiChow, and removes it with the command of Settings > Apps.
# For a throw-away Windows (CI) only: it installs for the current user.
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = 'Stop'
if (-not $env:CI) { throw 'This script installs and removes KiChow for the current user: run it in CI or a virtual machine.' }
$bad = 0
function Check($name, $ok, $seen = '') { if ($ok) { Write-Host "ok    $name  $seen" } else { $script:bad++; Write-Host "FAIL  $name  $seen" } }
function Entry { Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'KiChow*' } }
function UserPath { [Environment]::GetEnvironmentVariable('Path', 'User') }
$menu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\KiChow'

# an AI app with a server of its own
$cfg = Join-Path $env:APPDATA 'Claude\claude_desktop_config.json'
New-Item -ItemType Directory -Force (Split-Path $cfg) | Out-Null
[IO.File]::WriteAllText($cfg, "{\n  ""mcpServers"": {\n    ""other"": { ""command"": ""other.exe"", ""args"": [] }\n  },\n  ""theme"": ""dark""\n}\n".Replace('\n', "`n"))
$cfgBefore = (Get-FileHash $cfg).Hash; $pathBefore = UserPath
Check 'not installed before' (-not (Entry))

$t = Get-Date
$p = Start-Process $Setup '/S' -Wait -PassThru
Check 'setup ends with 0' ($p.ExitCode -eq 0) "exit $($p.ExitCode), $([int]((Get-Date) - $t).TotalSeconds) s"
$e = Entry
Check 'one entry in Settings > Apps' (@($e).Count -eq 1) "$($e.DisplayName) $($e.DisplayVersion), $($e.Publisher), $([int]($e.EstimatedSize / 1024)) MB"
if (-not $e) { exit 1 }
Check 'the icon of the entry exists' (Test-Path ($e.DisplayIcon -split ',')[0])
Check 'Start menu' (Test-Path $menu) ((Get-ChildItem $menu -ErrorAction SilentlyContinue).BaseName -join ', ')
$exe = Join-Path $e.InstallLocation 'bin\kichow.exe'
Check 'kichow starts' ((& $exe --version) -match '^kichow \d') (& $exe --version)
Check 'kichow is on PATH for new terminals' ((UserPath) -like "*$($e.InstallLocation)\bin*")
Check 'Claude Desktop is connected' ((Get-Content $cfg -Raw) -match '"kichow"')
Check 'the other server is still there' ((Get-Content $cfg -Raw) -match '"other"')
& $exe status | Select-Object -First 14 | Write-Host

# the same file again is what an update does
$p = Start-Process $Setup '/S' -Wait -PassThru
Check 'setup over an installed KiChow ends with 0' ($p.ExitCode -eq 0) "exit $($p.ExitCode)"
Check 'still one entry, and it starts' ((@(Entry).Count -eq 1) -and ((& $exe --version) -match '^kichow \d'))
Check 'PATH names it once' (@((UserPath) -split ';' | Where-Object { $_ -like "*KiChow*" }).Count -eq 1)

# an AI app has KiChow running while the user removes it
$psi = [Diagnostics.ProcessStartInfo]::new($exe, 'serve'); $psi.RedirectStandardInput = $true; $psi.RedirectStandardOutput = $true; $psi.UseShellExecute = $false
$live = [Diagnostics.Process]::Start($psi); Start-Sleep 3
Check 'a server runs' (-not $live.HasExited)

$t = Get-Date; $dir = $e.InstallLocation
Write-Host "removing with: $($e.QuietUninstallString)"
cmd /c "$($e.QuietUninstallString)"
while (((Test-Path $dir) -or (Entry)) -and ((Get-Date) - $t).TotalSeconds -lt 120) { Start-Sleep 1 }
Start-Sleep 2
Check 'the entry is gone' (-not (Entry)) "$([int]((Get-Date) - $t).TotalSeconds) s"
Check 'the program folder is gone' (-not (Test-Path $dir)) ((Get-ChildItem $dir -Recurse -ErrorAction SilentlyContinue | Select-Object -First 5).FullName -join '; ')
Check 'the Start menu folder is gone' (-not (Test-Path $menu))
Check 'PATH is as before' ((UserPath) -eq $pathBefore) "[$(UserPath)] / [$pathBefore]"
Check 'the server has stopped' ($live.HasExited)
Check 'the settings of the AI app are as before' ((Get-FileHash $cfg).Hash -eq $cfgBefore) (Get-Content $cfg -Raw)
$left = @(Get-ChildItem (Split-Path $cfg) -Filter '*kichow*') + @(Get-Item (Join-Path $env:USERPROFILE '.kichow') -ErrorAction SilentlyContinue)
Check 'nothing of KiChow is left' ($left.Count -eq 0) (($left.FullName) -join '; ')
if (Test-Path "$env:USERPROFILE\.kichow") { Get-ChildItem "$env:USERPROFILE\.kichow" -Recurse | Select-Object -First 20 -ExpandProperty FullName | Write-Host }
Write-Host "$bad problem(s)"; exit [Math]::Min($bad, 1)
