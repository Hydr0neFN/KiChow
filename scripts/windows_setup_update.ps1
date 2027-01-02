# KiChow-Setup.exe on a Windows that has KiChow already: an older release, the same version, a broken one, a newer one, a copy of uv.
# For a throw-away Windows (CI) only.
param([Parameter(Mandatory)][string]$Setup, [string]$Old = '1.2.7')
$ErrorActionPreference = 'Stop'
if (-not $env:CI) { throw 'This script installs and removes KiChow for the current user: run it in CI or a virtual machine.' }
$bad = 0
function Check($name, $ok, $seen = '') { if ($ok) { Write-Host "ok    $name  $seen" } else { $script:bad++; Write-Host "FAIL  $name  $seen" } }
function Entry { Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'KiChow*' } }
function Run($file) { (Start-Process $file '/S' -Wait -PassThru).ExitCode }
function Remove-KiChow { $d = (Entry).InstallLocation; cmd /c "$((Entry).QuietUninstallString)"; $t = Get-Date; while (((Test-Path $d) -or (Entry)) -and ((Get-Date) - $t).TotalSeconds -lt 120) { Start-Sleep 1 }; Start-Sleep 2 }
$new = [regex]::Match((Split-Path $Setup -Leaf), '\d+\.\d+\.\d+').Value
$dir = Join-Path $env:LOCALAPPDATA 'Programs\KiChow'; $exe = "$dir\bin\kichow.exe"
$claude = Join-Path $env:APPDATA 'Claude\claude_desktop_config.json'; $cursor = Join-Path $env:USERPROFILE '.cursor\mcp.json'
foreach ($f in $claude, $cursor) { New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null; [IO.File]::WriteAllText($f, '{"mcpServers": {"other": {"command": "other.exe", "args": []}}}') }
$before = (Get-FileHash $claude).Hash
$oldSetup = Join-Path $env:RUNNER_TEMP "KiChow-old-Setup.exe"
Invoke-WebRequest "https://github.com/Hydr0neFN/KiChow/releases/download/v$Old/KiChow-Setup.exe" -OutFile $oldSetup

Write-Host "--- $Old, then $new"
Check "$Old installs" ((Run $oldSetup) -eq 0) (& $exe --version)
& $exe uninstall --client cursor | Out-Null
$own = Join-Path $env:USERPROFILE '.kichow\parts.csv'; New-Item -ItemType Directory -Force (Split-Path $own) | Out-Null; Set-Content $own 'mine'
# what versions before 1.2.9 left in the program folder, and an older router
foreach ($f in "$dir\wheels\kichow-1.0.0-py3-none-any.whl", "$dir\LICENSES\gone.txt", "$dir\python\cpython-3.12.1-old\python.exe", "$env:USERPROFILE\.kichow\tools\freerouting-2.1.0.jar") { New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null; Set-Content $f 'x' }
$env:UV_CONSTRAINT = Join-Path $env:RUNNER_TEMP 'none.txt'; Set-Content $env:UV_CONSTRAINT 'kichow==0.0.1'
$code = Run $Setup; Remove-Item Env:UV_CONSTRAINT
Check 'an update that fails keeps the old version' (($code -ne 0) -and ((& $exe --version) -eq "kichow $Old") -and -not (Test-Path "$dir\old")) "exit $code, $(& $exe --version)"
Check "$new installs over it" ((Run $Setup) -eq 0)
Check 'the new version runs' ((& $exe --version) -eq "kichow $new") (& $exe --version)
Check 'one entry, with the new version' ((@(Entry).Count -eq 1) -and ((Entry).DisplayVersion -eq $new)) (Entry).DisplayVersion
Check 'the connected app stays connected' ((Get-Content $claude -Raw) -match '"kichow"')
Check 'the disconnected app stays disconnected' ((Get-Content $cursor -Raw) -notmatch '"kichow"')
Check 'the own file is as before' ((Get-Content $own) -eq 'mine')
$left = @(Get-ChildItem "$dir\wheels\kichow-*" | Where-Object { $_.Name -notlike "kichow-$new-*" }) + @(Get-Item "$dir\old", "$dir\gone", "$dir\python-dist", "$dir\LICENSES\gone.txt", "$dir\python\cpython-3.12.1-old", "$env:USERPROFILE\.kichow\tools\freerouting-2.1.0.jar" -ErrorAction SilentlyContinue)
Check 'nothing of the older version is left' ($left.Count -eq 0) ($left.FullName -join ' ')

Write-Host "--- a broken $new"
Remove-Item -Recurse -Force "$dir\tools\kichow\Lib\site-packages\copper_kicad"
& $exe --version 2>&1 | Out-Null; Check 'it is broken' ($LASTEXITCODE -ne 0)
Check 'Setup repairs it' (((Run $Setup) -eq 0) -and ((& $exe --version) -eq "kichow $new"))

Write-Host '--- a newer version is installed'
$key = Get-ChildItem 'HKCU:\Software' | Where-Object { (Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue).InstallDir -eq $dir } | Select-Object -First 1
if (-not $key) { $key = Get-ChildItem 'HKCU:\Software' -Recurse -Depth 2 -ErrorAction SilentlyContinue | Where-Object { (Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue).InstallDir -eq $dir } | Select-Object -First 1 }
Set-ItemProperty $key.PSPath Version '99.0.0'
$code = Run $Setup
Check 'a silent Setup does not replace it' (($code -ne 0) -and ((Get-ItemProperty $key.PSPath).Version -eq '99.0.0')) "exit $code"
Set-ItemProperty $key.PSPath Version $new

Write-Host '--- things of other programs, added after KiChow'
$j = Get-Content $claude -Raw | ConvertFrom-Json
$j.mcpServers | Add-Member later ([pscustomobject]@{ command = 'later.exe'; args = @('x') }); $j | Add-Member theme 'dark'
[IO.File]::WriteAllText($claude, ($j | ConvertTo-Json -Depth 9))
$paths = [Environment]::GetEnvironmentVariable('Path', 'User'); [Environment]::SetEnvironmentVariable('Path', "$paths;C:\later\bin", 'User')
$menu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Later'; New-Item -ItemType Directory -Force $menu | Out-Null; Set-Content "$menu\later.txt" 'x'
Check 'an update keeps them' (((Run $Setup) -eq 0) -and ((Get-Content $claude -Raw | ConvertFrom-Json).mcpServers.later.command -eq 'later.exe'))
Remove-Item $own; Remove-KiChow
Check 'removed' (-not (Test-Path $dir))
$j = Get-Content $claude -Raw | ConvertFrom-Json
Check 'the entries of others are all there' (($j.mcpServers.other.command -eq 'other.exe') -and ($j.mcpServers.later.command -eq 'later.exe') -and ($j.mcpServers.later.args[0] -eq 'x') -and ($j.theme -eq 'dark')) (Get-Content $claude -Raw)
Check 'the entry of KiChow is gone' (-not $j.mcpServers.kichow)
$now = [Environment]::GetEnvironmentVariable('Path', 'User')
Check 'PATH keeps the later entry and loses ours' (($now -like '*C:\later\bin*') -and ($now -notlike '*KiChow*')) $now
Check 'the Start menu of others is there' (Test-Path "$menu\later.txt")
[IO.File]::WriteAllText($claude, '{"mcpServers": {"other": {"command": "other.exe", "args": []}}}')

Write-Host '--- a copy of uv'
uv tool install -q "kichow==$Old"
$uvexe = Join-Path (uv tool dir --bin) 'kichow.exe'
& $uvexe link claude-desktop | Out-Null
Check 'the app starts the copy of uv' ((Get-Content $claude -Raw).Replace('\\', '\').Contains($uvexe) -or (Get-Content $claude -Raw) -match 'uv') (Get-Content $claude -Raw)
Check 'Setup installs beside it' ((Run $Setup) -eq 0)
Check 'the copy of uv is gone' (-not (Test-Path $uvexe))
Check 'the app starts the new copy' ((Get-Content $claude -Raw).Replace('\\', '\') -match [regex]::Escape($dir)) (Get-Content $claude -Raw)
Remove-KiChow
Check 'removed again' ((-not (Test-Path $dir)) -and ((Get-Content $claude -Raw) -notmatch '"kichow"'))
Write-Host "$bad problem(s)"; exit [Math]::Min($bad, 1)
