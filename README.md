# AI Workbench — lab assistant

A chat-first lab assistant for beginners building breadboard circuits. It plans the build,
watches the bench through an overhead camera and a sensing breadboard, and checks each step
with the student.

> Typed messages and suggested chat replies go to Claude through the Python backend with
> the current lab, step, materials and recent conversation. Guided bench checks, camera
> frames and board readings use demo data.

## Layout

| Column | What it does |
| --- | --- |
| **Sidebar** (left) | Where you are: course labs, setup checklist, build spec, parts, steps or tests, with a progress bar. |
| **Chat** (centre) | The conversation. Every check posts a collapsible *run log* (camera / board / plan / serial / code) before its verdict. Questions are numbered options (press **1**, **2** or **3**). Suggested replies sit above the composer. |
| **Context panel** (right) | Evidence for the current step: camera with detections, the row-by-row readings, a board map of plan vs. reality, the plan, code and serial, and a session timeline. |

The app bar shows the project switcher, the phases (Plan · Parts · Build · Test), bench status
(click it to open bench setup) and **Reset demo**.

## Getting started

### Option 1 — Dev container (recommended)

1. Install Docker plus VS Code with the *Dev Containers* extension (or use GitHub Codespaces).
2. Open the folder and choose **Reopen in Container**.
3. Dependencies are installed automatically (`npm ci`). Then run:

   ```sh
   npm run dev
   ```

   Port 5173 is forwarded and opens in your browser.

### Option 2 — Local Node

Requires Node 20.19+ (Node 22 recommended; see `.nvmrc`).

```sh
npm ci
npm run dev        # http://localhost:5173
```

With Python 3.10 or newer, start the backend from the repository root in a second PowerShell terminal.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --reload-dir backend --port 8000
```

Set `ANTHROPIC_API_KEY` in the root `.env` for chat and image analysis. Restart the backend
after editing this file. You can select a model with `CLAUDE_MODEL`.
Open [the Lab 3 chat](http://localhost:5173/?scene=check) and try “I swapped in a 220 and
it didn't do anything.” To try a real photo in the [API docs](http://localhost:8000/docs),
upload a close-up JPEG, PNG or WebP (up to 5 MiB) as `image` to `POST /api/vision/analyze`.
Pass the returned JSON object as `vision` alongside your `message` in `POST /api/assist`.
Supply a fresh photo after swapping a component.

## Breadboard scanner

`vision/` holds the scanner that reads the real bench: one overhead photo in, every part with
the breadboard holes or Arduino pins its ends are in out. It is classical computer vision
(OpenCV), with no model and no API key. The backend runs it through `backend/scanner.py`.

| Endpoint | What it does |
| --- | --- |
| `POST /api/vision/scan/camera` | Takes a photo with the bench camera and scans it. |
| `POST /api/vision/scan` | Scans an uploaded photo: `image`, plus `zoom`, the zoom it was taken at. |
| `GET /api/vision/scan/picture` | The latest scan's photo with every part and pin drawn on it (JPEG). |
| `GET /api/vision/live` | The live view: the camera's video with the latest reading drawn over it, as pictures for an `<img>` (`multipart/x-mixed-replace`). `view` is `camera` or `close-up`, `width` is 320 to 1920. |
| `GET /api/vision/live/status` | Whether the live view has video, and one line on what it shows. Asking keeps the camera running. |
| `GET /api/vision/live/reading` | The reading the live view is drawing: `{"vision": detector JSON, "age_seconds": age of its photo}`. 404 while there is none. |

Both scan endpoints return the detector JSON that the assistant prompt describes, and the live
reading has it under `vision`. Pass it as `vision` in `POST /api/assist`. `vision/mock/` has
sample results, and `vision/mock/README.md` explains the format.

In normal mode the Overhead camera panel shows the live view (`src/components/panel/LiveCamera.jsx`,
`backend/live_view.py`). The video is for showing only: each reading comes from a full-resolution
photo, one after another while something on the bench moves and one every quarter of a minute
while nothing does, so the drawing can be ten to twenty seconds behind the video. The camera and
the scanner run only while a page is open, and stop ten seconds after the last one closes.

Under the camera are the two cards of the first prototype. **Board readings** (`BoardReadings.jsx`)
lists volts, milliamps and milliwatts for rows 1 to 8; nothing measures the board yet, so every
value is a dash in both modes. **Parts** (`Parts.jsx`, `partsData.js`) shows what needs attention,
the lab's parts as need / have, and the extras. In normal mode its numbers come from the live
reading: every part of a kind the scanner sees, on the board or on the desk, counted against what
Lab 3 needs. The scanner tells kinds apart, not resistor values or LED colours. In mock mode the
card shows the demo's wrong-resistor text.

The bench camera is an Android phone running the IP Webcam app, mounted looking straight down
at the breadboard and the Arduino. Copy `vision/config.example.json` to `vision/config.json`
and put in the phone's address. A scan takes about ten seconds.

It reads jumper wires, LEDs, resistors, the kit's trimmer potentiometer and a small DC motor
(with which lead is positive) on a full-size or half-size breadboard beside an Arduino Uno,
and names parts lying loose on the desk. It does not read LED polarity or resistor values.
`vision/evaluate.py` scores it against the boards recorded in `vision/truth.json`; the photos
those name are kept out of git.

In normal mode each chat question carries the live view's latest reading: the frontend fetches
it just before `POST /api/assist` and sends it as `vision`, with `context.camera_available` true
and the photo's age as `context.vision_age_seconds` (`withLiveReading` in `src/state/live.js`).
The reply's header says what was sent. With no reading (camera off, or no board in sight) the
question goes with an empty `vision`, as before. Mock mode sends no reading.

## Scripts

| Command | Description |
| --- | --- |
| `npm run dev` | Vite dev server with hot reload (port 5173). |
| `npm run build` | Production build to `dist/`. |
| `npm run preview` | Serve the production build (port 4173). |
| `npm run lint` | ESLint (flat config). |
| `npm run check` | Lint + build. Run this before committing. |

## Walking through the demo

The app opens directly into Lab 3. Mock mode starts at the resistor troubleshooting example; normal mode starts with an empty conversation. Other lab and scene selection options are disabled. Reset demo restores the Lab 3 example; New session clears the real conversation.

Things to try during a build: type *done* (or click the suggested reply), answer with the
number keys, ask *"how do I read bands?"* or *"why 13 mA?"*, click **Show me on camera**,
or mark a check as **Wrong call**.

## Project structure

```
.devcontainer/          Dev container (Node 22, npm ci, ports 5173/4173)
backend/                FastAPI backend: Claude chat and photo analysis (main.py), scanner bridge (scanner.py), live view (live_view.py)
vision/                 Breadboard scanner (Python, OpenCV); see "Breadboard scanner" above
public/camera/          Stand-in overhead camera frames (SVG)
src/
  main.jsx              Entry: fonts, styles, <App />
  App.jsx               Shell: reducer, simulated check timer, number-key shortcuts
  state/session.js      The whole demo flow as a reducer (scenes, handlers, ?scene= presets)
  assistant/replies.js  Scripted replies used to populate demo presets
  data/lab.js           Lab content, camera boxes and crops, readings, sketch
  components/
    AppBar.jsx          Project switcher, phases, bench status, reset
    sidebar/            Per-scene sidebars (timeline, progress, tips)
    chat/               Thread, message kinds, rich blocks (cards, options, chart, diff…)
    panel/              Context panel: camera view (live or mock), board readings, parts, board map
    ui/                 Icons and primitives (tags, buttons, status, resistor…)
  styles/
    tokens.css          Colours, type, sizes
    app.css             Component styles and responsive rules (stacks below 1000px)
```

### How the flow works

Chat messages go to `/api/assist`. The reducer in `src/state/session.js` handles the guided
controls. Messages are `assistant`, `you`, `activity`, `divider` or `runlog`, and assistant
messages carry typed `blocks`. A long-running check sets `state.pending`, and `App` resolves it
after ~1 s so the UI can show *Checking…*. Because the session is a pure reducer, each
`?scene=` preset is just a list of actions replayed from the start.

To connect real hardware later, replace the `RESOLVERS` in `session.js` with calls to the
camera and board services. The message and block shapes can stay the same.

## Mock mode and normal mode

Copy `.env.example` to `.env` (or add the setting to your existing `.env` without overwriting backend secrets). Set `VITE_MOCK_MODE=true` for demo presets, or `false` for a fresh real session (default). Restart Vite after changing it. Mock mode retains the existing Claude chat integration and scripted demo controls. Normal mode ignores scene URL presets, starts with no chat or checklist, sends messages to the existing `/api/assist` endpoint without simulated evidence, and displays the first planning checklist returned by Claude. Checkboxes are self-reported, not verified. Camera integration is not implemented here. The backend is unchanged. Never prefix API keys with VITE_.
