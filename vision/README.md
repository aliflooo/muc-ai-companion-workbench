# Workbench Vision

The vision module of the AI workbench companion (CS 7470, Project 4). It watches a
breadboard and Arduino Uno through an overhead camera and reports which parts are
plugged into which holes and pins.

**Status:** finding the board and Uno works on real photos, including at webcam
resolution. Reading parts has been tried on one hand-held photo session, which read
poorly because the camera moved between shots; a fixed-camera test is next. The live
webcam view (`benchvision live`) is ready to try. See [docs/TESTING.md](docs/TESTING.md).

## How it works

1. **Find the board.** A breadboard is a few hundred identical holes on an exact 2.54 mm
   grid, so it serves as its own calibration target. From an empty-board frame, the
   module works out the board's size, its rail layout, which end is row 1 (from where the
   printed numbers sit), which rail is + (from the printed stripes), and where the Uno
   is, by its pin holes, so black boards work too. The Uno is found again whenever it moves.
   Nothing needs printing.
2. **Wait until it's still.** Analysis runs once each time the picture settles.
3. **Find what changed.** Each settled view is flattened and compared with the previous
   one, so a new part is understood on its own, however crowded the board is.
4. **Place the part.** Shape and colour give a rough part type. Holes that stopped being
   open, plus a model of how tall connectors lean in the camera's view, give its leads.
5. **Build the netlist.** Breadboard strips and wires are merged into electrical nodes.

## Using it from code

```python
from benchvision.vision import BenchVision

vision = BenchVision(hfov_deg=70)   # the camera's horizontal angle of view
vision.calibrate(empty_board_frame)

vision.observe(settled_frame)   # call once per settled frame
vision.scan()                   # everything on the board, as plain JSON
vision.verify({"type": "wire", "between": ["uno:D13", "b10"], "color": "green"})
```

`verify` returns `"pass"`, `"fail"` or `"unsure"` with a reason. Holes in the same
breadboard strip count as the same place, because they're electrically identical.
`scan` returns:

```json
{
  "components": [
    {"id": "w1", "type": "wire", "type_conf": 0.7, "color": "green",
     "leads": [{"at": "uno:D13", "conf": 0.9}, {"at": "b10", "conf": 0.8}]}
  ],
  "nets": [["b10", "uno:D13"]],
  "shorts": []
}
```

Terminals are named `a1` to `j30` (holes), `T+:3` or `B-:12` (Top and Bottom power
rails) and `uno:D13` (Arduino pins).

## Setup

```powershell
python -m venv C:\Users\Jason\.virtualenvs\workbench-vision
C:\Users\Jason\.virtualenvs\workbench-vision\Scripts\Activate.ps1
pip install -e ".[dev,heic]"
pytest
```

Keep the environment outside OneDrive, which would otherwise sync thousands of files.

## Live view

`benchvision live` opens a window with the camera picture, the board and parts drawn over
it, and a side panel listing what's on the board. It calibrates on the empty board by
itself, then reads the board each time the picture goes still. With `--build`, it ticks
off that build's steps. After every reading it rewrites `out/live/state.json`, which other
programs can read. Keys and setup are in [docs/TESTING.md](docs/TESTING.md#test-4-live-webcam).

From code, `benchvision.live.LiveSession` does the same without a window: pass it frames
with `feed(frame, timestamp)`, and read `session.view` or `session.state_json()`.

## Commands

| Command | What it does |
|---|---|
| `benchvision check PHOTO` | Finds the board in an empty-board photo and draws the grid |
| `benchvision steps BUILD` | Prints a reference build as a checklist |
| `benchvision session FOLDER --build BUILD` | Reads step-by-step photos and scores them |
| `benchvision cameras` | Lists the cameras, with a picture from each |
| `benchvision live --source 1 --build blink` | Live view: watches a webcam and shows what's on the board |
| `benchvision demo` | Writes a synthetic photo session, no hardware needed |
| `benchvision selftest` | Measures accuracy on synthetic builds |
| `benchvision mat` | Writes the optional printed mat (copies are in `docs/`) |

Options go before the command: `--hfov` sets the camera's angle of view, which phone
photos otherwise supply themselves, `--board half|full` overrides the detected size, and
`--mat` uses the printed mat as a fallback.

## Not built yet

- Hand tracking. For now, motion and large-change checks stand in for it.
- A trained part detector, to replace the shape and colour rules.
- Reading a board that's already built when the session starts. This relies on
  watching changes, so it needs the trained detector.
- Parts beyond wires, resistors, LEDs and tact switches, such as sensors and pots.
- Split power rails, found on some full-size boards.
- Working out the lens by itself. A wrong angle of view hurts accuracy, and for now it
  comes from the photo or from `--hfov`.
