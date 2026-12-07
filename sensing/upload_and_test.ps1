# Compile the sensing-breadboard sketch, upload it to the Mega, then run ID / STATUS / SELFTEST / SCAN
# and save what the Mega answers. Results: upload_log.txt and selftest_output.txt next to this script.
param([switch]$TestOnly)
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$cli  = Join-Path $here 'bin\arduino-cli.exe'
if (-not (Test-Path $cli)) { $c = Get-Command arduino-cli -ErrorAction SilentlyContinue; if ($c) { $cli = $c.Source } }   # or arduino-cli on PATH
$log  = Join-Path $here 'upload_log.txt'
$out  = Join-Path $here 'selftest_output.txt'
$sketch = Join-Path $here 'sensing_breadboard_mux'
Set-Content -Path $log -Value "run $(Get-Date -Format s)" -Encoding UTF8
Remove-Item $out -ErrorAction SilentlyContinue
function Log($s) { Write-Host $s; Add-Content -Path $log -Value $s -Encoding UTF8 }
function Run([string[]]$a) { & $cli @a 2>&1 | ForEach-Object { $l = "$_"; Write-Host $l; Add-Content -Path $log -Value $l -Encoding UTF8 }; return $LASTEXITCODE }
function UsbReport {
  Log "== what Windows sees (serial ports, USB devices, anything with a problem)"
  $d = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
         $_.Class -eq 'Ports' -or $_.FriendlyName -match 'Arduino|CH34|CP210|FTDI|Serial|Unknown|ATmega|Mega' -or $_.Status -ne 'OK' }
  Log ($d | Select-Object Status, Class, FriendlyName, InstanceId | Format-Table -AutoSize | Out-String -Width 220)
}

Log "== arduino-cli"; [void](Run @('version'))
if (-not $TestOnly) {
  Log "== board support (one-time download if missing)"
  [void](Run @('core','update-index'))
  [void](Run @('core','install','arduino:avr'))
}

Log "== ports"
$raw = (& $cli board list --format json 2>$null | Out-String)
Add-Content -Path $log -Value $raw -Encoding UTF8
$j = $raw | ConvertFrom-Json
$list = if ($j.detected_ports) { $j.detected_ports } else { $j }
$cands = @()
foreach ($p in $list) {
  $pt = if ($p.port) { $p.port } else { $p }
  if ($pt.protocol -ne 'serial') { continue }
  $boards = @($p.matching_boards) + @($p.boards) | Where-Object { $_ }
  $isMega = [bool]($boards | Where-Object { $_.fqbn -like 'arduino:avr:mega*' })
  $cands += [pscustomobject]@{ addr = $pt.address; label = $pt.protocol_label; mega = $isMega; boards = (($boards | ForEach-Object { $_.name }) -join ', ') }
}
Log ($cands | Format-Table -AutoSize | Out-String)
$mega = @($cands | Where-Object { $_.mega })
$usb  = @($cands | Where-Object { $_.label -like '*USB*' })
if ($mega.Count -eq 1) { $port = $mega[0].addr }
elseif ($mega.Count -eq 0 -and $usb.Count -eq 1) { $port = $usb[0].addr }
elseif ($cands.Count -eq 0) { UsbReport; Log "RESULT: NO_PORTS"; exit 2 }
else { UsbReport; Log "RESULT: AMBIGUOUS_PORT (unplug the other Arduino and run again)"; exit 2 }
Log "== using $port"

if (-not $TestOnly) {
  Log "== compile + upload"
  $rc = Run @('compile','--fqbn','arduino:avr:mega:cpu=atmega2560','--upload','-p',$port,$sketch)
  if ($rc -ne 0) { Log "RESULT: UPLOAD_FAILED ($rc)"; exit 3 }
  Log "RESULT: UPLOAD_OK"
} else { Log "== test only (sketch already on the Mega)" }

Log "== talking to the sketch"
Start-Sleep -Milliseconds 1500
$sp = New-Object System.IO.Ports.SerialPort $port, 115200, 'None', 8, 'One'
$sp.DtrEnable = $true; $sp.ReadTimeout = 300
$buf = New-Object System.Text.StringBuilder
function Pump([int]$ms) { $t = [Environment]::TickCount; while (([Environment]::TickCount - $t) -lt $ms) { try { $s = $sp.ReadExisting(); if ($s) { [void]$buf.Append($s) } } catch {}; Start-Sleep -Milliseconds 50 } }
try {
  $sp.Open(); Pump 3500
  foreach ($c in @('ID', 'STATUS', 'SELFTEST', 'SCAN')) { [void]$buf.Append(">> $c`r`n"); $sp.Write("$c`n"); Pump 8000 }
} catch { [void]$buf.Append("SERIAL ERROR: $_`r`n") } finally { if ($sp.IsOpen) { $sp.Close() } }
$buf.ToString() | Set-Content -Path $out -Encoding UTF8
Write-Host $buf.ToString()
Log "RESULT: DONE"
