# Testing on real hardware

These tests find out how the pipeline does with a real board, real parts and a real
camera. They go from quick to thorough, and each one is useful on its own. Test 4 is the
live webcam view.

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
- On a webcam, lock the focus once the board is sharp (press F in the live view).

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

## Test 4: live webcam

This watches the board through a webcam and reads it each time you take your hands away.

1. Plug the webcam in and find its number:

   ```powershell
   benchvision cameras
   ```

   This saves a picture from each camera to `out/cameras`, so you can tell which number
   is which. Virtual cameras such as NVIDIA Broadcast and OBS are listed too, so skip
   those. NVIDIA Broadcast's effects would change the picture.

2. Mount the webcam looking down at the board, as straight down as you can. A clamp or a
   stack of books works. The whole breadboard and the Uno's pin headers must be in view.
   The board should fill at least a third of the picture's width at 1080p, or half at
   720p. Any smaller and the holes are too few pixels across to find.

3. Start the live view, with your webcam's number and lens angle:

   ```powershell
   benchvision --hfov 70 live --source 1 --build blink --save data/real/live_01
   ```

   `--build` is optional. With it, a checklist of that build's steps is ticked off as you
   go. `--save` keeps every frame it reads, so the session can be replayed later.

4. Start with the board empty and hold still. It calibrates by itself, then draws a green
   outline around the board and orange dots on the Uno's pins. If they don't line up,
   press **C** to calibrate again. **G** shows every hole.

5. Build. Add one part, then take your hands out of view. Within a couple of seconds the
   part appears, with a ring on each hole it's in. A **?** marks a hole it's unsure of.

**Keys**

| Key | What it does |
|---|---|
| C | Calibrate again. Clear the board first |
| Space | Read the board now, without waiting for it to be still |
| U | Undo the last reading. If a part was misread, fix it if needed, then press Space |
| N | Mark the current build step done, when you can see it's right but it wasn't read |
| G | Show or hide every hole |
| F | Lock or unlock the camera's focus |
| S | Save a screenshot to `out/live` |
| Q | Quit, and print everything on the board |

**What it writes**

- `out/live/state.json` is rewritten after every reading. It holds the parts on the
  board, the nets, the build's progress and recent events. The guidance agent can read it
  from there.
- With `--save`, `data/real/live_01` gets `000.jpg` (the empty board) and one picture per
  reading. `benchvision session data/real/live_01` replays it. Calibrating again starts a
  new folder (`live_01_2`).

**Webcam tips**

- Ask for 1080p if it can do it (the default). It prints the size it got when it starts.
- The lens angle is the webcam's *horizontal* field of view. Spec sheets often give the
  diagonal, which is larger: a Logitech C920 is 78 degrees diagonal, about 70 horizontal.
- An Android phone can stand in for a webcam on Windows 11, through Phone Link
  (Settings, Bluetooth & devices, Mobile devices). It then shows up in
  `benchvision cameras`.
- To watch a recording instead, pass the file: `live --source recording.mp4`.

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
