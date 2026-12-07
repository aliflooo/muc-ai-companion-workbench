# Find the Mega, make sure Python has pyserial, then run protopilot_run.py. Log: full_run_log.txt
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$cli = Join-Path $here 'bin\arduino-cli.exe'
if (-not (Test-Path $cli)) { $c = Get-Command arduino-cli -ErrorAction SilentlyContinue; if ($c) { $cli = $c.Source } }   # or arduino-cli on PATH
$log = Join-Path $here 'full_run_log.txt'
Set-Content -Path $log -Value "run $(Get-Date -Format s)" -Encoding UTF8
Remove-Item (Join-Path $here 'full_run_output.json') -ErrorAction SilentlyContinue
function Log($s) { Write-Host $s; Add-Content -Path $log -Value $s -Encoding UTF8 }
function RunLog($exe, [string[]]$a) { & $exe @a 2>&1 | ForEach-Object { $l = "$_"; Write-Host $l; Add-Content -Path $log -Value $l -Encoding UTF8 }; return $LASTEXITCODE }

$j = (& $cli board list --format json 2>$null | Out-String) | ConvertFrom-Json
$list = if ($j.detected_ports) { $j.detected_ports } else { $j }
$port = $null
foreach ($p in $list) { $pt = if ($p.port) { $p.port } else { $p }
  if ((@($p.matching_boards) + @($p.boards) | Where-Object { $_ -and $_.fqbn -like 'arduino:avr:mega*' })) { $port = $pt.address } }
if (-not $port) { Log "RESULT: NO_MEGA"; exit 2 }
Log "== Mega on $port"

$py = $null; $pyArgs = @()
$cands = @()
foreach ($n in @('py', 'python', 'python3')) {
  $c = Get-Command $n -ErrorAction SilentlyContinue
  if ($c -and $c.Source -notlike '*WindowsApps*') { $cands += , @($c.Source, $(if ($n -eq 'py') { '-3' } else { '' })) }
}
$more = @("$env:USERPROFILE\.platformio\penv\Scripts\python.exe", "$env:USERPROFILE\anaconda3\python.exe",
          "$env:USERPROFILE\miniconda3\python.exe", "C:\ProgramData\anaconda3\python.exe", "C:\ProgramData\miniconda3\python.exe")
$more += @(Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "C:\Python3*\python.exe", "C:\Program Files\Python3*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
foreach ($m in $more) { if (Test-Path $m) { $cands += , @($m, '') } }
foreach ($c in $cands) {
  $a = @($c[1]) | Where-Object { $_ }
  $v = & $c[0] @a -c "import sys; print(sys.version.split()[0])" 2>$null
  if ($LASTEXITCODE -eq 0 -and $v) { $py = $c[0]; $pyArgs = $a; Log "== Python $v at $($c[0])"; break }
}
Log ("== looked for Python in: " + (($cands | ForEach-Object { $_[0] }) -join '; '))
if (-not $py) { Log "RESULT: NO_PYTHON"; exit 3 }
& $py @pyArgs -c "import serial" 2>$null
if ($LASTEXITCODE -ne 0) { Log "== installing pyserial"; [void](RunLog $py ($pyArgs + @('-m', 'pip', 'install', '--user', '--quiet', 'pyserial'))) }

Log "== running protopilot_run.py"
$rc = RunLog $py ($pyArgs + @((Join-Path $here 'protopilot_run.py'), $port))
Log "RESULT: DONE ($rc)"
