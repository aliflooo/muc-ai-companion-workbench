# Sensing breadboard

The breadboard on the stand is wired to an Arduino Mega that measures what is plugged into
rows 1 to 8 and the power rails. This folder holds the Mega's sketch (firmware 0.3-mux) and
the Python program that talks to it.

While the app runs, the backend talks to the Mega for you (`backend/sensing.py`). The
scripts here are for uploading the sketch and for testing the board by itself.

> **Only one program can use the Mega's port at a time.** Stop the backend and close the
> Serial Monitor before you run anything here.

## What's here

| File | What it is |
| --- | --- |
| `sensing_breadboard_mux/sensing_breadboard_mux.ino` | The Mega's sketch |
| `host/sbb.py` | The Python client: the `Rig` class (scan, status, live, edit, volts, self-test), a summary of a scan for the assistant (`for_llm`) and tool definitions (`TOOLS`) |
| `standin.py` | A stand-in for the Mega with one fixed, made-up circuit. The backend uses it when `SENSING_PORT=simulated` |
| `protopilot_run.py` | Runs everything once: status, self-test, scan, power on, voltages and current, power off. Writes `full_run_output.json` |
| `run_full.bat` | Double-click to run `protopilot_run.py`. About 30 seconds. Log: `full_run_log.txt` |
| `run_tests.bat` | Double-click for a self-test and a scan, without uploading. Results: `selftest_output.txt` |
| `upload_and_test.bat` | Double-click to compile and upload the sketch, then self-test and scan. Log: `upload_log.txt` |

The `.bat` files run the `.ps1` scripts beside them, which find the Mega's port by themselves.

## Setting up

- **Python 3 with `pyserial`.** The repository's `requirements.txt` installs it. `run_full.bat`
  also looks for Python and installs `pyserial` when it is missing.
- **`arduino-cli`**, for the double-click scripts. They use it to find the Mega and to
  upload. They look for it in a `bin` folder next to them (`sensing\bin\arduino-cli.exe`),
  then on your PATH.
- **Or upload from the Arduino IDE.** Open the sketch, pick **Arduino Mega or Mega 2560** and
  the Mega's port, and press Upload.

The sketch expects an LM4040 board's 4.096 V output on A3. Without one it falls back to the
Mega's own reference, and the self-test says so.

## The two modes

- **Edit mode, green LED.** The rails are off and parts are safe to move. A scan finds every
  resistor with its value, every LED or diode with its direction, each capacitor and each
  jumper wire.
- **Live mode, red LED.** The rails are powered. The board reads the voltage on each strip,
  the rail voltage and the current. Over the limit (300 mA unless changed) it drops back to
  edit mode and the red LED blinks.

The button (D7) switches between them. The Mega starts in edit mode every time its port is
opened.

The rails get their power from the student's Arduino. Its 5 V must reach the board at
row 63, hole j, or the rails stay at about 0 V. On the stand, the wire in the Arduino's 5V
socket does this.

## Running one action

From PowerShell in this folder, with the Mega's port in place of `COM4`:

```powershell
python host\sbb.py --port COM4 scan
```

The actions are `scan`, `status`, `volts`, `live` and `edit`. Each run reconnects, which puts
the Mega back in edit mode, so `live` and then `volts` as two runs will not stay live. Use
`run_full.bat` or the Serial Monitor for that.

## Serial commands

In the Arduino IDE's Serial Monitor: **115200 baud**, line ending **New Line**. Upper or
lower case both work, and every reply is one line of JSON.

The 18 test points are `1L` to `8L`, `1R` to `8R`, `P+` and `P-`. L is the a-e half of a row
and R the f-j half. The numbers are not the rows printed on the board: the backend
translates them (`ROW_UNDER` in `backend/sensing.py`).

**Any time**

| Command | What it does |
| --- | --- |
| `ID` | Firmware name, version and test-point names |
| `STATUS` | Mode, the Mega's 5 V (`vcc_mv`), LM4040 found (`ref`), rail voltage, current, trip, INA219 found (`ina`) |
| `MODE LIVE` | Powers the rails. Refused with `rail_short` or `over_current` |
| `MODE EDIT` | Cuts power to the rails |
| `VOLTS` | Voltage on all 16 strips (1L-8L, then 1R-8R), rail voltage and current |
| `LIMIT 150` | Sets the trip current in mA, 20 to 450 (300 at start) |
| `CAPTURE 1L 2L 3L 256 100` | On/off levels of up to 3 strips: 256 samples, 100 µs apart |
| `DUT HOLD` / `RELEASE` / `PULSE` | Holds the student's Arduino in reset, lets it run, or resets it once |
| `DUT AUTO` / `DUT MANUAL` | Whether a scan holds the student's Arduino in reset by itself (auto at start) |
| `BUTTON LOCAL` / `BUTTON HOST` | Whether the button switches mode itself (at start), or only reports the press |

**Edit mode only**

| Command | What it does |
| --- | --- |
| `SCAN` | Finds every part and wire between the 18 test points |
| `SELFTEST` | Checks the tester core, the LM4040 and every multiplexer channel |
| `PAIR 1L 1R` | Measures between two test points |
| `HFE 1L 2L 3L` | Transistor gain, pins in the order C B E (add `PNP` for a PNP) |

The Mega also reports things by itself: `{"event":"button"}`, a mode change,
`{"event":"trip","ma":...}` when the current goes over the limit, and `refused` with the
reason.

To try live mode by hand, send `STATUS`, `MODE LIVE`, `VOLTS`, `STATUS`, `MODE EDIT`, in
that order.

## What has been checked

- The sketch compiles for the ATmega2560.
- The firmware passes all of its simulator tests.
- On the real board, on 2 December: the self-test's core checks all passed, all 16 strips
  were connected, the INA219 was found, and a 330 Ω resistor between `1L` and `1R` read 327 Ω.
