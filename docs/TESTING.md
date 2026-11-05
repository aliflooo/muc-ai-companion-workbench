# Testing on real hardware

So far the pipeline has only seen synthetic images. These tests find out what changes
with a real board, real parts and a real camera. They go from quick to thorough, and
each one is useful on its own.

Everything below runs from the `workbench-vision` folder. The Python environment lives
outside OneDrive, at `C:\Users\Jason\.virtualenvs\workbench-vision`, so start with:

```powershell
C:\Users\Jason\.virtualenvs\workbench-vision\Scripts\Activate.ps1
```

If you use a full-size breadboard (63 rows), add `--board full` right after
`benchvision` in every command, for example `benchvision --board full mat`.

## Setup

1. Print [mat_half.pdf](mat_half.pdf), or [mat_full.pdf](mat_full.pdf) for a full-size
   board, on US Letter at **100% / Actual size**. Measure the bar on the sheet: it should
   be 50 mm. `benchvision mat` regenerates these.
2. Tape the sheet to the desk.
3. Put the Uno on its outline with the USB port to the left, and the breadboard on its
   outline with row 1 on the left. A few millimetres off is fine, but rotating the
   board 180 degrees will swap its row numbers.
4. Point the camera straight down. All the markers must be in frame.

**Camera tips**

- Use a tripod, or rest the phone on something stable. Holding it by hand can work, but
  a fixed camera is what the final system needs, so it's the better test.
- Raise the camera and zoom in if you can (2x on a phone is ideal). From a close, wide
  angle, tall parts appear to lean sideways by several holes.
- Keep the lighting steady and avoid glare on the board.
- On a webcam, turn off auto-focus and auto-exposure if the software allows it.

## Test 1: does the grid line up? (5 minutes)

This is the go/no-go test. Take one photo of the **empty** board, save it to
`data/real/empty.jpg`, then run:

```powershell
benchvision check data/real/empty.jpg --out out/check.jpg
```

Open `out/check.jpg`. Green circles should sit on every breadboard hole, including the
power rails, and orange circles on every Uno pin. Look closely at the rails: their
position varies between breadboard makers, so they're the likeliest to be off.

## Test 2: a labelled build (20 minutes)

This gives the first real accuracy number. See the steps with:

```powershell
benchvision steps blink
```

1. Make a folder, such as `data/real/blink_01`.
2. Take photo 1 of the empty board. Name it `00.jpg`.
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
benchvision live --source 0 --save data/real/live_01
```

Press **c** with the board empty to calibrate, build as normal, and press **q** to
quit. Each time you pause, it reads the board and prints what changed. `--save` keeps
those frames so they can be replayed later. It stops when you close it, and prints the
final scan.

## What to send back

Photos are ignored by git, so anything in `data/` stays on your machine. Tell me the
folder names and I can read them directly. It also helps to know:

- Which breadboard you have (half or full size, and the brand if it's printed on it)
- Which camera you used, and roughly how high above the desk
- Which jumper wires you have: with black plastic connectors, or bare pre-cut ones
