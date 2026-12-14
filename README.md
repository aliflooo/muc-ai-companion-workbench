# AI Workbench Companion

A lab assistant for beginners building Arduino circuits on a breadboard. It helps plan a
project, watches the bench through an overhead camera and a sensing breadboard, and checks
each step as the student builds.

Built for CS 7470 Mobile and Ubiquitous Computing at Georgia Tech.

## What it does

- **Plans the build.** Pick a ready-made project (Blink an LED, Spin a fan, Learn the basics)
  or describe your own in the chat. The assistant drafts a parts list, numbered steps and an
  Arduino sketch.
- **Watches the bench.** A phone above the bench takes photos, and the scanner reads which
  hole or Arduino pin each lead is in. The sensing breadboard measures what a camera cannot
  see: a resistor's value, an LED's direction, and the voltages and current once the power
  is on.
- **Checks each step.** Every question and every press of **Done** goes to the assistant
  with fresh readings. It ticks the step, or says what differs.
- **Uploads the sketch.** When the student agrees, the app compiles the sketch and uploads
  it to their Arduino.

Nothing checks a plan the assistant writes, and the plan's card says so.

## What's in the repository

| Folder | What it is |
| --- | --- |
| `src/` | The web app (React, Vite) |
| `backend/` | The server (Python, FastAPI). It asks Claude, runs the scanner, talks to the sensing breadboard and uploads sketches |
| `vision/` | The breadboard scanner (OpenCV). See [vision/README.md](vision/README.md) |
| `sensing/` | The sensing breadboard's firmware and Python client. See [sensing/README.md](sensing/README.md) |

## Getting started

The chat needs only the web app, the backend and an API key. The camera, the sensing
breadboard and the Arduino are each optional.

### 1. The web app

Needs Node 20.19 or newer (22 is recommended, see `.nvmrc`).

```sh
npm ci
npm run dev        # http://localhost:5173
```

If you use VS Code with Docker, **Reopen in Container** sets this part up for you. Then run
`npm run dev` inside the container.

### 2. The backend

Needs Python 3.10 or newer. From the repository root, in a second terminal:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --reload-dir backend --port 8000
```

The backend's own API pages are then at <http://localhost:8000/docs>.

### 3. Settings

Create a file named `.env` in the repository root. Git ignores it.

| Setting | What it does |
| --- | --- |
| `ANTHROPIC_API_KEY` | Needed for the chat |
| `CLAUDE_MODEL` | Which Claude model answers. Set a current one, such as `claude-haiku-5-5`, which we tested with. The code's own default, `claude-sonnet-4-5`, is an older model that may no longer be available |
| `SENSING_PORT` | The sensing breadboard's serial port, such as `COM4`, when it is not found by itself. `simulated` uses a stand-in board |
| `ARDUINO_CLI` | Where `arduino-cli` is, when it is not where the Arduino IDE puts it |
| `VITE_MOCK_MODE` | `true` opens the scripted demo instead of a real session |
| `VITE_BACKEND_URL` | The backend's address, when it is not `http://localhost:8000` |

Restart the backend after changing one of the first four, and Vite after changing one of the
last two. Never put a key in a `VITE_` setting: those are sent to the browser.

### 4. The hardware

- **Camera.** An Android phone running the IP Webcam app, mounted looking straight down at
  the breadboard and the Arduino. Copy `vision/config.example.json` to `vision/config.json`
  and put in the phone's address.
- **Sensing breadboard.** Plug its Arduino Mega into the computer the backend runs on. The
  backend finds it by its USB id.
- **The student's Arduino.** Plug it into the same computer. Uploading a sketch needs the
  Arduino IDE installed with support for the board. An UNO R4 needs "Arduino UNO R4 Boards"
  from the Boards Manager.

When one of these is missing, the assistant answers without that reading.

## Using it

The page has three columns: the lab steps and the chat history on the left, the chat in the
middle, and the bench on the right (the live camera view, the board's readings and the parts
list).

1. **Pick or plan a project.** The buttons above the text box offer the ready-made ones. To
   build something else, describe it. The plan appears as a card and stays a draft until the
   build starts.
2. **Start building.** Press **Start building**, or say so. From here the steps change only
   when the student asks for a change or agrees to one.
3. **Work through the steps.** **Done** has the assistant check the current step against the
   bench and tick it. **Explain more** and **Debug** ask about that step. A step can also be
   ticked by hand.
4. **Upload the sketch.** At the upload step the assistant shows the sketch and offers
   **Upload it for me** or **Edit it together**.

Sessions are kept in the browser, up to 30 of them, and listed under **Chat history**. They
are not shared between browsers.

## Things worth knowing

- **Build in rows 1 to 8.** The sensing breadboard is wired under those rows and the power
  rails. The ready-made projects sit there, and the assistant plans inside them.
- **Green is edit mode, red is live mode.** In edit mode the rails are off, parts are safe
  to move, and the board measures them. In live mode the rails are powered and the board
  reads voltages and current. The button on the stand switches, and so does the Board
  readings card. Above 300 mA the board trips back to edit mode.
- **A sketch runs only in live mode.** In edit mode the stand holds the student's Arduino in
  reset.
- **Ground goes to a − rail.** A jumper from a row straight to one of the Arduino's GND pins
  goes around the stand's switch, and the sensing breadboard then measures nothing. The card
  and the assistant say so when it happens.
- **The backend holds the Mega's serial port.** Stop the backend before you open the Serial
  Monitor, upload the Mega's sketch or run the scripts in `sensing/`.
- **Readings lag.** A scan takes about ten seconds, so the drawing over the video can be ten
  to twenty seconds behind. A question waits up to half a minute for a photo taken after the
  last movement on the bench.
- **The camera tells kinds of part apart, not values.** It does not read resistor values or
  LED polarity. Parts it cannot see at all, such as a transistor, are listed apart in the
  parts list.

## Mock mode

`VITE_MOCK_MODE=true` opens the first prototype's scripted demo: Lab 3, at a wrong-resistor
check, with stand-in camera pictures and made-up readings. Typed messages still go to
Claude. **Reset demo** starts it over. Things to try: type *done*, answer a question with the
number keys, or click **Show me on camera**.

## API

The pages at `/docs` list every field. In short:

| Endpoint | What it does |
| --- | --- |
| `POST /api/assist` | A chat question with the project, its steps and the readings (`vision`, `measurements`). Returns the reply, the ticks to change, and a plan or a sketch when there is one |
| `GET /api/health` | Says the backend is up |
| `POST /api/vision/scan/camera` | Takes a photo with the bench camera and scans it |
| `POST /api/vision/scan` | Scans an uploaded photo (`image`, and the `zoom` it was taken at) |
| `GET /api/vision/scan/picture` | The last scan's photo with every part and pin drawn on it |
| `GET /api/vision/live` | The live view: the camera's video with the latest reading drawn over it. `view` is `camera` or `close-up` |
| `GET /api/vision/live/status` | Whether the live view has video. Asking keeps the camera running |
| `GET /api/vision/live/reading` | The latest reading and its age. `?current=true` waits for one taken after the last movement |
| `POST /api/vision/analyze` | Has Claude describe an uploaded photo. The page no longer uses it |
| `GET /api/sensing/status` | What the Board readings card shows |
| `GET /api/sensing/reading` | The board's readings, to send with a question. With the power off it measures the parts afresh first |
| `POST /api/sensing/power` | `{"on": true}` or `{"on": false}`. 409 when the board refuses, as it does over a shorted rail |
| `POST /api/sensing/scan` | Measures the parts again. Needs the power off |
| `GET /api/sensing/scan/raw` | The firmware's own lines from the last scan, for looking into an odd reading |
| `GET /api/arduino/status` | Whether a sketch can be uploaded from here, and why not when it cannot |
| `POST /api/arduino/upload` | `{"code": sketch}`: compiles it and uploads it to the student's Arduino |

The scanner's result format is described in [vision/mock/README.md](vision/mock/README.md).

## For developers

| Command | What it does |
| --- | --- |
| `npm run dev` | Vite dev server with hot reload (port 5173) |
| `npm run build` | Production build to `dist/` |
| `npm run preview` | Serves the production build (port 4173) |
| `npm run lint` | ESLint |
| `npm run check` | Lint and build. Run this before committing |

Where things are:

```
backend/
  main.py               The assistant: its prompt (SYSTEM_PROMPT), the reply's format (AssistResponse), all endpoints
  scanner.py            Runs the scanner in vision/
  live_view.py          The live camera view
  sensing.py            The line to the sensing breadboard, and its row table (ROW_UNDER)
  arduino.py            Compiles and uploads sketches with arduino-cli
src/
  App.jsx               The page's shell
  state/live.js         A real session: the project, its steps, the chat request, saved chats
  state/session.js      The scripted demo of mock mode
  data/projects.js      The ready-made projects, with their steps and parts
  data/lab.js           The demo's lab content
  components/           The app bar, sidebar, chat and bench panel
  styles/               Colours and sizes (tokens.css) and the components' styles
public/camera/          Stand-in camera pictures for mock mode
vision/                 The breadboard scanner
sensing/                The sensing breadboard's firmware, client and test scripts
```

Three details that are easy to trip over:

- **Row names.** The firmware calls a strip `3L` or `8R`. The backend turns that into the
  row printed on the board with `ROW_UNDER`. The stand's wiring crosses two pairs of rows on
  the a-e side, so it is a table and not a formula. If the stand is rewired, change it there.
- **The reply is a fixed format.** Claude must answer as `AssistResponse`, and the backend
  rejects anything else. `step_checks` holds what the readings show for each step,
  `step_updates` the ticks to set or take away, and `project_action` tells the page to take
  a new plan (`set_plan`) or start the build (`start_build`).
- **No board at hand.** `SENSING_PORT=simulated` swaps in `sensing/standin.py`, which answers
  for one fixed circuit with made-up numbers. The card and every reading then say
  "simulated".
