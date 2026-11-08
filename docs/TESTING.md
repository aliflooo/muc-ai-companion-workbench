# Testing on real hardware

So far the pipeline has only seen synthetic images. These tests find out what changes
with a real board, real parts and a real camera. They go from quick to thorough, and
each one is useful on its own.

Everything below runs from the `workbench-vision` folder. The Python environment lives
outside OneDrive, at `C:\Users\Jason\.virtualenvs\workbench-vision`, so start with:

```powershell
C:\Users\Jason\.virtualenvs\workbench-vision\Scripts\Activate.ps1
```

## Setup

Nothing needs printing. Put the breadboard and the Uno flat on the desk, wherever
suits you, and point the camera straight down so that both are completely in frame.

**Camera tips**

- **Keep the camera still between photos.** Use a tripod or phone stand, and don't turn
  the phone between shots. The board itself is followed wherever it goes, but the wires,
  the Uno and the desk aren't on the board's surface, so a moved camera makes them look
  changed. Hand-held sessions read poorly for this reason.
- Fill the frame as far as you can, since more pixels per hole means better readings.
- Raise the camera and zoom in if you can (2x on a phone is ideal). From a close, wide
  angle, tall parts appear to lean sideways by several holes.
- Keep the lighting steady and avoid glare on the board.
- On a webcam, turn off auto-focus and auto-exposure if the software allows it.

**Tell it about the lens**

Readings depend on how high the camera is, which can only be worked out from the lens.

- **Phone photos:** the photo records it, as long as it arrives as the original file.
  Messaging apps and some uploads strip that data, and the tools then print "a typical
  value". Copy photos over USB or another way that keeps the original, or pass the angle.
- **Samsung Galaxy S25 at 1x:** `--hfov 72`. Stay at the same zoom for a whole session.
- **Webcams:** look up the horizontal field of view for your model and pass it, as in
  `benchvision --hfov 70 live`. Without it, a typical 65 degrees is assumed, and a value
  far from the truth makes readings much worse.

## Test 1: does it find the board? (2 minutes)

This is the go/no-go test. Take one photo of the **empty** board and Uno, save it to
`data/real/empty.jpg`, then run:

```powershell
benchvision check data/real/empty.jpg --out out/check.jpg
```

Open `out/check.jpg`. Check that:

- Green circles sit on every breadboard hole, including the power rails.
- Orange circles sit on every Uno pin.
- The labels `a1`, `j1` and so on match the numbers and letters printed on your board.
  If row numbers are backwards, everything else will be wrong.

The tool also prints any warnings, such as not finding the Uno.

## Test 2: a labelled build (20 minutes)

This gives the first real accuracy number. See the steps with:

```powershell
benchvision steps blink
```

1. Make a folder, such as `data/real/blink_01`.
2. Take a photo of the empty board. Name it `00.jpg`.
3. Do step 1, move your hands away, and take a photo named `01.jpg`.
4. Repeat for each step, with no hands in any photo. Don't move the camera if you can
   avoid it.

Then run:

```powershell
benchvision session data/real/blink_01 --build blink
```

It prints what it read at each step and a score, and writes overlays to `out/blink_01`.
Larger builds work the same way: `button` has 10 steps, `traffic` has 13.

## Test 3: mistakes (10 minutes)

Run the `blink` steps again, but put one part in the wrong row on purpose, and note
which one. The most important question is whether the system lets a wrong part pass.

## Test 4: live camera

With a webcam connected:

```powershell
benchvision --hfov 70 live --source 0 --save data/real/live_01
```

Press **c** with the board empty to calibrate, build as normal, and press **q** to
quit. Each time you pause, it reads the board and prints what changed. `--save` keeps
those frames so they can be replayed later. It stops when you close it, and prints the
final scan.

## If it can't find the board

There's a printed mat to fall back on: print [mat_half.pdf](mat_half.pdf) or
[mat_full.pdf](mat_full.pdf) on US Letter at **100% / Actual size**, put the Uno and board
on their outlines (USB to the left, row 1 on the left), and add `--mat` to each command,
as in `benchvision --mat check data/real/empty.jpg`. Use it only if the steps above fail.

## What to send back

Photos are ignored by git, so anything in `data/` stays on your machine. Tell me the
folder names and I can read them directly. It also helps to know:

- Which breadboard you have (half or full size, and the brand if it's printed on it)
- Which camera you used, and roughly how high above the desk
- Which jumper wires you have: with black plastic connectors, or bare pre-cut ones
