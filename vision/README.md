# Breadboard scanner

Reads the bench from one overhead photo: every part on the breadboard, and the hole or
Arduino pin each of its ends is in. It is classical computer vision (OpenCV), with no
trained model and no API key.

The app runs it through `backend/scanner.py`. Everything here also runs by itself.

## What it reads

- Jumper wires, LEDs, resistors, the kit's trimmer potentiometer, and a small DC motor with
  its fan. For the motor it says which lead is positive.
- A full-size or a half-size breadboard, beside an Arduino Uno.
- Parts lying loose on the desk, by name: wires, an LED, a resistor, a potentiometer, a
  motor, a fan or a push button.

It does not read resistor values, LED polarity, or a push button plugged into the board. On
the project's stand it leaves out the stand's own LEDs, button and wires (`stand.py`).

## Setting up

1. Install the Python packages in the repository's `requirements.txt`. OpenCV is pinned
   there on purpose: a newer version reads one hole differently.
2. Mount an Android phone running the IP Webcam app about 45 cm above the bench, looking
   straight down, with the board and the Arduino both in view.
3. Copy `config.example.json` to `config.json` and put in the phone's address. `zoom` is the
   phone zoom the photos are taken at.

## Running it

From this folder:

| Command | What it does |
| --- | --- |
| `python scan.py` | Takes a photo and scans it. Prints the result and writes it to `output/scan.json`, beside the photo and two pictures of what was found |
| `python scan.py --image photo.jpg` | Scans a saved photo |
| `python live.py` | Opens the live view: the phone's video with the latest reading drawn over it. Space reads again, `v` switches to a close-up, `q` quits |
| `python capture.py` | Only takes a photo, into `captures/` |
| `python evaluate.py` | Scores the scanner against the answer key |

A scan takes about ten seconds. [mock/README.md](mock/README.md) explains the result's
format and has sample files.

## Scoring a change

`truth.json` is the answer key: 38 photos of 14 layouts, with the hole or pin of every lead
checked on the real board. `python evaluate.py` scans them all and counts the leads it names
exactly right. Run it after every change to the detector, because a fix for one layout can
break another. `--layout` or `--photo` narrows it to part of the key.

The photos are not in git, only the small `.json` beside each one that records its zoom. So
scoring works only on a machine that has them in `captures/`.

`python tools/score_all.py OUT_DIR 3` scores three photos at a time and keeps each full
result. `python tools/compare_runs.py DIR_A DIR_B` lists what changed between two such runs.

## How it works

1. **Find the board.** Its holes sit on an exact 2.54 mm grid, so the board is its own
   calibration target. The photo is flattened to a top-down view at a fixed scale, and the
   printed rail stripes say which way round the board is.
2. **Find the Arduino** by fitting the known layout of its header sockets.
3. **Separate the parts** from a model of the bare board built from the same photo, and sort
   them by shape and colour.
4. **Place each end** in the nearest hole or pin. Tall parts lean away from the point under
   the camera, so each is first shifted back by its height.

## Files

| File | What it does |
| --- | --- |
| `breadboard.py` | Finds the board and its grid of holes |
| `arduino.py` | Finds the Arduino and its sockets |
| `detect.py` | Finds the parts and the holes they are in |
| `stand.py` | What is fixed to the stand, so a reading can leave it out |
| `capture.py` | Takes photos from the phone |
| `scan.py`, `live.py`, `evaluate.py` | The commands above |
| `tools/` | Helpers for scoring and tuning. `fake_phone.py` serves a saved photo the way the phone does, to try `live.py` without it |
| `mock/` | Sample results |
| `src/benchvision/`, `tests/`, `docs/` | The earlier reader, described next |

## The earlier reader: benchvision

`src/benchvision/` is the reader that was built first. It calibrates on an empty board, then
reads each part as it is added, by comparing one settled view with the next. The app does
not use it, because it needs the camera and the board to stay still from the empty board
on. `arduino.py` still borrows its Arduino pin layout and its first pass at finding the
sockets, so the folder has to stay.

It wants an older OpenCV than the scanner, so give it an environment of its own. If the
repository is in a synced folder such as OneDrive, keep that environment outside it.

```powershell
python -m venv C:\venvs\benchvision
C:\venvs\benchvision\Scripts\Activate.ps1
pip install -e ".[dev,heic]"
pytest
```

From code, the entry point is `benchvision.vision.BenchVision`: `calibrate` on an empty
board, `observe` each settled frame, then `scan` or `verify`. It names rails `T+:3` or
`B-:12` (top and bottom), which is not how the scanner names them (see `mock/README.md`).

| Command | What it does |
| --- | --- |
| `benchvision check PHOTO` | Finds the board in an empty-board photo and draws the grid |
| `benchvision steps BUILD` | Prints a reference build as a checklist |
| `benchvision session FOLDER --build BUILD` | Reads step-by-step photos and scores them |
| `benchvision cameras` | Lists the cameras, with a picture from each |
| `benchvision live --source 1 --build blink` | Watches a webcam and shows what is on the board |
| `benchvision demo` | Writes a synthetic photo session, with no hardware needed |
| `benchvision selftest` | Measures accuracy on synthetic builds |
| `benchvision mat` | Writes the optional printed mat (copies are in `docs/`) |

Options go before the command: `--hfov` sets the camera's angle of view, `--board half|full`
overrides the detected size, and `--mat` uses the printed mat as a fallback.

It reads only wires, resistors, LEDs and tact switches, and it cannot read a board that is
already built when it starts. Its walkthrough for testing on real hardware is in
[docs/TESTING.md](docs/TESTING.md).
