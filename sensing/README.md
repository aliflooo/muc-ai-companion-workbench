# ProtoPilot sensing breadboard: program

The firmware for the Arduino Mega (mux build, v0.3-mux) and the Python program that talks to it.

## What's in here

| File | What it is |
| --- | --- |
| `sensing_breadboard_mux/sensing_breadboard_mux.ino` | The Mega sketch. Set for the LM4040 board's 4.096 V output on A3; if the LM4040 is missing it falls back to the Mega's own reference and the self-test says so |
| `host/sbb.py` | Python client: `Rig` class (scan, status, live, edit, volts, selftest), the scan-to-AI summary (`for_llm`), and the tool definitions for the AI agent (`TOOLS`) |
| `protopilot_run.py` | Runs everything once: status, self-test, scan, power on, voltages and current, power off. Writes `full_run_output.json` |
| `run_full.bat` / `run_full.ps1` | Double-click to run `protopilot_run.py` (finds the Mega's port and Python, installs pyserial if needed). Log: `full_run_log.txt` |
| `run_tests.bat` | Double-click: self-test and a scan, no upload. Results: `selftest_output.txt` |
| `upload_and_test.bat` / `upload_and_test.ps1` | Double-click: compile and upload the sketch, then self-test and scan. Log: `upload_log.txt` |

## Setting it up

The double-click scripts use `arduino-cli`. They look for it in a `bin` folder next to them, then on your PATH.
The easiest way is to unzip this over `C:\Users\kylea\arduino-cli`, which already has `bin\arduino-cli.exe`.

Python 3 with `pyserial` is needed for the host program. `run_full.bat` finds Python (including PlatformIO's copy)
and installs pyserial itself.

To upload without the scripts, open the sketch in the Arduino IDE, pick **Arduino Mega or Mega 2560** and the
Mega's port (COM4 on your PC), and press Upload.

**Only one program can use the Mega's port at a time.** Close the Serial Monitor before running any of the .bat
files, and close the .bat window before opening the Serial Monitor.

## Running it

- `run_full.bat`: the full program, about 30 seconds. Results in `full_run_output.json`.
- `run_tests.bat`: self-test and scan only.
- One action at a time, from PowerShell in this folder:

  ```
  & "$HOME\.platformio\penv\Scripts\python.exe" host\sbb.py --port COM4 scan
  ```
  Actions: `scan`, `status`, `volts`, `live`, `edit`. Each run reconnects, which restarts the Mega in edit mode,
  so `live` and then `volts` in two separate runs won't stay live. Use `run_full.bat` or the Serial Monitor for that.

## Serial commands

Arduino IDE Serial Monitor: **115200 baud**, line ending **New Line**. Commands are case-insensitive and every
reply is one line of JSON. Test points are `1L`-`8L`, `1R`-`8R`, `P+` and `P-`.

**Any time**

| Command | What it does |
| --- | --- |
| `ID` | Firmware name, version and test-point names |
| `STATUS` | Mode, the Mega's 5 V (`vcc_mv`), LM4040 found (`ref`), rail voltage, current, trip, INA219 found (`ina`) |
| `MODE LIVE` | Power your breadboard's rails. Refused with `rail_short` or `over_current` |
| `MODE EDIT` | Cut power to the rails |
| `VOLTS` | Voltage on all 16 strips (1L-8L then 1R-8R), rail voltage and current |
| `LIMIT 150` | Trip current in mA, 20-450 (default 300) |
| `CAPTURE 1L 2L 3L 256 100` | On/off levels of up to 3 strips: 256 samples, 100 us apart |
| `DUT HOLD` / `RELEASE` / `PULSE` | Hold your Arduino in reset, let it run, or reset it once |
| `DUT AUTO` / `DUT MANUAL` | Whether scans hold your Arduino in reset automatically (default auto) |
| `BUTTON LOCAL` / `BUTTON HOST` | Whether the button switches mode itself (default), or only reports the press |

**Edit mode only (rails off)**

| Command | What it does |
| --- | --- |
| `SCAN` | Find every part and wire between the 18 test points |
| `SELFTEST` | Check the tester core, the LM4040 and every mux channel |
| `PAIR 1L 1R` | Measure between two test points |
| `HFE 1L 2L 3L` | Transistor gain, pins in the order C B E (add `PNP` for a PNP) |

The Mega also prints events by itself: `{"event":"button"}`, a mode change, `{"event":"trip","ma":...}` when the
current goes over the limit, and `refused` with the reason.

A live test, in order: `STATUS`, `MODE LIVE`, `VOLTS`, `STATUS`, `MODE EDIT`. Your Arduino's 5 V must be connected
to row 63 hole j, or the rails stay at about 0 V.

## LEDs and button

- Green: edit mode (rails off, safe to change parts).
- Red: live mode (rails powered). Blinking red: it tripped on over-current and switched back to edit.
- Button (D7): switches between edit and live.

## Checked

- The sketch compiles for the ATmega2560.
- The firmware passes all of its simulator tests.
- On your board (Dec 2): self-test core all true, all 16 strips connected, INA219 found, and a 330 ohm resistor
  between 1L and 1R read as 327 ohm.
