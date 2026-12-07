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
| `GET /api/vision/live/reading` | The reading the live view is drawing: `{"vision": detector JSON, "age_seconds": age of its photo, "current": whether the photo postdates the last movement on the bench}`. With `?current=true` it waits for such a reading, half a minute at most. 404 while there is none. |

Both scan endpoints return the detector JSON that the assistant prompt describes, and the live
reading has it under `vision`. Pass it as `vision` in `POST /api/assist`. `vision/mock/` has
sample results, and `vision/mock/README.md` explains the format.

In normal mode the Overhead camera panel shows the live view (`src/components/panel/LiveCamera.jsx`,
`backend/live_view.py`). The video is for showing only: each reading comes from a full-resolution
photo, one after another while something on the bench moves and one every quarter of a minute
while nothing does, so the drawing can be ten to twenty seconds behind the video. The camera and
the scanner run only while a page is open, and stop ten seconds after the last one closes.

Under the camera are the two cards of the first prototype. **Board readings** (`BoardReadings.jsx`)
shows what the sensing breadboard measures in rows 1 to 8 (see "Sensing breadboard" below); in
mock mode, and with no board connected, every value is a dash. **Parts** (`Parts.jsx`, `partsData.js`) shows what needs attention,
the project's parts as need / have, and the extras. In normal mode its numbers come from the live
reading: every part of a kind the scanner sees, on the board or on the desk, counted against what
the session's project needs (see "Projects" below). The scanner tells kinds apart, not resistor
values or LED colours, and parts it cannot see at all (a transistor, a diode) are listed apart.
In mock mode the card shows the demo's wrong-resistor text.

The bench camera is an Android phone running the IP Webcam app, mounted looking straight down
at the breadboard and the Arduino. Copy `vision/config.example.json` to `vision/config.json`
and put in the phone's address. A scan takes about ten seconds.

It reads jumper wires, LEDs, resistors, the kit's trimmer potentiometer and a small DC motor
(with which lead is positive) on a full-size or half-size breadboard beside an Arduino Uno,
and names parts lying loose on the desk. It does not read LED polarity or resistor values.
`vision/evaluate.py` scores it against the boards recorded in `vision/truth.json`; the photos
those name are kept out of git.

In normal mode each chat question carries the live view's reading: the frontend fetches it
just before `POST /api/assist` and sends it as `vision`, with `context.camera_available` true
and the photo's age as `context.vision_age_seconds` (`withLiveReading` in `src/state/live.js`).
The assistant is to answer about the bench as it is, so the fetch waits for a reading whose
photo was taken after the question was asked or after the last movement the video showed:
no wait when nothing has moved, ten to twenty seconds when something just has. The chat says
"Waiting for the camera's next reading of the bench" meanwhile. `context.vision_current` tells
the assistant whether it got one; after half a minute the last reading goes anyway, as not current.
The reply's header says what was sent. With no reading (camera off, or no board in sight) the
question goes with an empty `vision`, as before. Mock mode sends no reading.

## Sensing breadboard

`sensing/` holds the sensing breadboard's own program: the sketch for its Arduino Mega
(`sensing_breadboard_mux/`), the Python client that talks to it (`host/sbb.py`) and scripts
to upload and test it. `sensing/README.md` describes them and the serial commands. The board
is wired under rows 1 to 8 and the power rails (the stand's own wires join the two pairs), and has two modes:

- **Power off** (the firmware's edit mode): the rails are cut, and a scan measures between
  every pair of its 18 test points. It finds each resistor with its value, each LED or diode
  with its direction, each capacitor and each jumper wire.
- **Power on** (live mode): the rails are powered, and it reads the voltage on each of the 16
  strips, the rail voltage and the current. It trips back to power off over 300 mA.

`backend/sensing.py` keeps one connection to the Mega and asks for its state twice a second
while a page is open. It finds the Mega by its USB id; name the port as `SENSING_PORT` in
`.env` (for example `SENSING_PORT=COM4`) if it does not. The connection stays open while the
backend runs, because opening the port resets the Mega and cuts the power to the circuit. So
stop the backend before using the Serial Monitor, uploading the sketch or running the scripts
in `sensing/`.

| Endpoint | What it does |
| --- | --- |
| `GET /api/sensing/status` | What the card shows: power on or off, rail volts, milliamps and milliwatts, the voltage of each row's two halves, and the parts last measured |
| `GET /api/sensing/reading` | The readings to pass as `measurements` to `POST /api/assist`. With the power off the parts are measured afresh first, which takes a few seconds |
| `POST /api/sensing/power` | `{"on": true}` or `{"on": false}`. 409 when the board refuses, as it does over a shorted rail |
| `POST /api/sensing/scan` | Measure the parts again. Needs the power off |
| `GET /api/sensing/scan/raw` | The firmware's own lines of the last scan, for looking into a reading that seems wrong |
| `GET /api/arduino/status` | Whether a sketch can be uploaded to the student's Arduino from here: `available`, `board`, `port`, and `problem` when it cannot |
| `POST /api/arduino/upload` | `{"code": sketch}`: compile it and upload it to the student's Arduino. Replies `ok`, `stage` (`find`, `compile`, `upload`) and the tool's `output` |

In normal mode the Board readings card shows these and has the two buttons, and each chat
question carries the readings as `measurements`, with `context.sensing_available` true, next
to the camera's reading. The reply's header says so. `SYSTEM_PROMPT` tells the assistant what
the readings establish: a resistor's value and an LED's direction with the power off, and
voltages and current with it on.

The firmware names a strip by number and side, such as `3L`. The backend calls a strip by the
camera's name for the same holes, so `3L` is `row 6 a-e`, with L as a-e and R as f-j. Which
printed row a strip is under depends on how the stand is wired, so it is a table (`ROW_UNDER`
in `backend/sensing.py`), found by walking a wire from the + rail along all sixteen row
halves. The numbers run against the board's printing (strip 1 is under row 8), and on the a-e
side the stand's wiring crosses two pairs of neighbours: rows 2 and 3, and rows 4 and 5. If the
stand is rewired, the table is the one place to change. The ready-made projects
(`src/data/projects.js`) sit in rows 1 to 8, and the assistant is told to plan inside them.

**Uploading the sketch.** The student's Arduino stays plugged into the computer the backend runs
on, and the app can compile and upload to it (`backend/arduino.py`). It uses `arduino-cli`, the
tool the Arduino IDE brings with it, so the IDE must be installed with support for the board
(Tools > Board > Boards Manager; an UNO R4 needs "Arduino UNO R4 Boards"). `ARDUINO_CLI` in `.env`
names the tool if it is somewhere else. The board is whichever one the tool recognises on a port
that is not the sensing breadboard's. When the upload step comes the assistant returns the sketch
(`sketch`) and asks whether to upload it or to edit it together first (`offer_upload`); the page
shows the two as buttons, uploads only on that click, and tells the assistant how it went
(`context.upload_result`), which ticks the step or explains the compiler's error.
In edit mode the stand holds the Arduino in reset, so the backend has the sensing breadboard let
it go for the upload and hold it again after; the sketch starts once the stand is in live mode.

**Ground goes to the − rail.** A jumper from a row straight to one of the Arduino's GND pins goes
around the stand's switch. The circuit then stays grounded in edit mode, the sensing breadboard
finds every row held low, and it measures nothing. The card and the assistant say so
(`cannot_measure`), the assistant plans ground to a − rail, and the ready-made projects do too.

`SENSING_PORT=simulated` swaps in `sensing/standin.py`, which answers the firmware's commands
for one fixed circuit with made-up numbers, so the card and the chat can be worked on without
the board. The card and every reading then say "simulated".

## Projects

In normal mode a session starts with no project. The assistant asks which circuit to build, and
the suggestions above the text box offer the ready-made ones: Blink an LED, Spin a fan, and Learn
the basics. Their steps and parts are written out in `src/data/projects.js`, so picking one needs
no assistant and gives the same plan every time. To plan something else, describe it in the chat:
in plan mode `POST /api/assist` may return a `plan` (title, goal, steps with a title and a
detail each, and parts with a kind and a quantity) beside its message, and the app shows it as a
card and makes it the session's project.

A project is a draft until the build is started, by pressing **Start building** or by saying so
in the chat: the assistant asks whether the student is ready at the points where that makes
sense, and `project_action: "start_build"` in its reply starts the build. Once started, the Lab
steps are fixed.

The assistant ticks the steps. Every question during the build goes out with what the camera and
the sensing breadboard read, and the reply carries `step_checks` (each ticked step and the open
one held against those readings) and `step_updates` (the ticks to set or take away). A step the
readings show done is ticked; one they show wrong is left open, or unticked, and the student is
told what differs; one nothing can see (an upload) is ticked on the student's word. The app asks
for such a check by itself when the build starts (`context.auto_check`), so a first step like
"Check the green LED" is ticked from the board's power state without the student doing anything.
A step can still be ticked by hand in the list.

A project changes only on the student's say-so. When they wonder about a change ("can we use two
LEDs?"), the assistant says what it would be and asks whether to make it. When they tell it to,
or agree, its reply carries the whole changed plan with `project_action: "set_plan"`. A draft is
simply replaced. During the build the Lab steps move to the changed plan at once, the steps that
kept their names, from the first one on, keep their ticks, and the plan's card has **Go back to
the plan before**. A changed plan that arrives without `set_plan` is only an offer: its card asks
whether to switch to it. **New session** starts again with no project.

The suggestions above the text box (`src/components/chat/Suggestions.jsx`, worked out by
`suggestions` in `src/state/live.js`) follow the session, one click each. With no project they
are the ready-made circuits. With a draft: **Start building**, and two questions about the plan.
During the build they act on the first unticked step: **Done** has the assistant check it
against the bench and tick it (typing just "done" does the same), **Explain more** asks the
assistant about that step, and **Debug** asks it in debug mode what could be wrong. An option
that asks the assistant sends the same message typing it would.

**Chat history**, under the Lab steps on the left, lists the sessions this browser has kept, the
last one touched first. A session joins the list once something is picked or said in it. Clicking
one opens it with its project, steps and ticks as they were; **New session** leaves the open one
in the list; the × on a line deletes that chat after a yes. Reloading the page reopens the chat
that was open. The sessions are in the browser's `localStorage` (`workbench.chats.v1`, at most 30,
written by `saveChats` in `src/state/live.js`), so they are not shared between browsers or people,
and two tabs open at once overwrite each other's list.

A plan the assistant writes is not checked by anything, and the card says so. The prompt in
`backend/main.py` tells it how a breadboard's holes are joined and to trace each plan before
returning it. The session's state is in `src/state/live.js`.

## Scripts

| Command | Description |
| --- | --- |
| `npm run dev` | Vite dev server with hot reload (port 5173). |
| `npm run build` | Production build to `dist/`. |
| `npm run preview` | Serve the production build (port 4173). |
| `npm run lint` | ESLint (flat config). |
| `npm run check` | Lint + build. Run this before committing. |

## Walking through the demo

Mock mode opens directly into Lab 3, at the resistor troubleshooting example. Normal mode starts with no project and offers the ready-made ones (see "Projects" above). Other lab and scene selection options are disabled. Reset demo restores the Lab 3 example; New session starts a new conversation with no project, and the one before stays in the chat history.

Things to try during a build: type *done* (or click the suggested reply), answer with the
number keys, ask *"how do I read bands?"* or *"why 13 mA?"*, click **Show me on camera**,
or mark a check as **Wrong call**.

## Project structure

```
.devcontainer/          Dev container (Node 22, npm ci, ports 5173/4173)
backend/                FastAPI backend: Claude chat and photo analysis (main.py), scanner bridge (scanner.py), live view (live_view.py), sensing breadboard (sensing.py)
vision/                 Breadboard scanner (Python, OpenCV); see "Breadboard scanner" above
sensing/                Sensing breadboard: Mega sketch, Python client and test scripts; see "Sensing breadboard" above
public/camera/          Stand-in overhead camera frames (SVG)
src/
  main.jsx              Entry: fonts, styles, <App />
  App.jsx               Shell: reducer, simulated check timer, number-key shortcuts
  state/session.js      The whole demo flow as a reducer (scenes, handlers, ?scene= presets)
  state/live.js         Normal mode's session: the project, its steps, the chat request
  assistant/replies.js  Scripted replies used to populate demo presets
  data/lab.js           Lab content, camera boxes and crops, readings, sketch
  data/projects.js      The ready-made projects a new session offers, with their steps and parts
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

Copy `.env.example` to `.env` (or add the setting to your existing `.env` without overwriting backend secrets). Set `VITE_MOCK_MODE=true` for demo presets, or `false` for a fresh real session (default). Restart Vite after changing it. Mock mode retains the existing Claude chat integration and scripted demo controls. Normal mode ignores scene URL presets, starts a new session with no project (or reopens the chat that was open before a reload), sends messages to the `/api/assist` endpoint without simulated evidence, and takes its Lab steps from the project that is picked or planned (see "Projects"). Checkboxes are self-reported, not verified. `VITE_BACKEND_URL` points the page at a backend other than `http://localhost:8000`. Never prefix API keys with VITE_.
