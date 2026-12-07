"""Compiling a sketch and uploading it to the student's Arduino.

This uses arduino-cli, the command-line tool the Arduino IDE itself is built on and brings
with it, so nothing more is installed: the boards the IDE supports are the boards this
supports. The student's Arduino is whichever board the tool recognises on a USB port that
is not the sensing breadboard's (that one is an Arduino too, a Mega, and is never written to).

Nothing here decides to upload. The page calls `upload` when the student presses the button.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from . import sensing

LIST_TIMEOUT = 20.0       # seconds for the tool to list boards or cores
COMPILE_TIMEOUT = 300.0   # seconds for a compile: the first one for a board builds its whole core
UPLOAD_TIMEOUT = 120.0
STATUS_GOOD_FOR = 5.0     # seconds a status is reused: listing the ports takes about a second
OUTPUT_KEPT = 3000        # characters of the tool's output passed on, from the end
SKETCH_MAX = 100_000      # characters of sketch taken
SKETCH_NAME = "workbench_sketch"
SENSING_FQBN = "arduino:avr:mega"   # the sensing breadboard's kind of board: passed over when another is there

# Where the Arduino IDE keeps its copy of the tool, and the settings it runs it with
IDE_TOOL = "resources/app/lib/backend/resources/arduino-cli"
IDE_HOMES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Arduino IDE",
    Path(os.environ.get("PROGRAMFILES", "")) / "Arduino IDE",
    Path("/Applications/Arduino IDE.app/Contents"),
    Path("/opt/arduino-ide"),
]
IDE_CONFIG = Path.home() / ".arduinoIDE" / "arduino-cli.yaml"

NO_TOOL = ("The Arduino IDE's command-line tool (arduino-cli) was not found. Install the Arduino IDE, "
           "or name the tool's path as ARDUINO_CLI in .env.")

_uploading = threading.Lock()
_status: tuple[float, dict[str, Any]] | None = None


def _tool() -> str | None:
    named = os.getenv("ARDUINO_CLI", "").strip()
    if named:
        return named if Path(named).is_file() else None
    found = shutil.which("arduino-cli")
    if found:
        return found
    for home in IDE_HOMES:
        for name in (IDE_TOOL + ".exe", IDE_TOOL):
            if (home / name).is_file():
                return str(home / name)
    return None


def _run(tool: str, *args: str, timeout: float) -> subprocess.CompletedProcess:
    settings = ["--config-file", str(IDE_CONFIG)] if IDE_CONFIG.is_file() else []
    quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run([tool, *settings, "--no-color", *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **quiet)


def _listed(tool: str, *args: str) -> Any:
    done = _run(tool, *args, "--format", "json", timeout=LIST_TIMEOUT)
    return json.loads(done.stdout) if done.returncode == 0 and done.stdout.strip() else None


def _look(tool: str) -> dict[str, Any]:
    """Which board a sketch would go to, and whether one can."""
    none = {"available": False, "board": None, "port": None, "fqbn": None}
    listing = _listed(tool, "board", "list")
    if listing is None:
        return {**none, "problem": "The Arduino tool could not list the boards that are plugged in."}
    sensing_port = sensing.board.port()
    boards = []
    for found in listing.get("detected_ports", []):
        port, matches = found.get("port", {}).get("address"), found.get("matching_boards") or []
        if port and matches and port != sensing_port:
            boards.append({"board": matches[0].get("name"), "port": port, "fqbn": matches[0].get("fqbn")})
    if len(boards) > 1:   # the sensing breadboard's Mega, while its bridge is not connected to it
        boards = [board for board in boards if board["fqbn"] != SENSING_FQBN] or boards
    if not boards:
        return {**none, "problem": "No Arduino found on a USB port. Plug the Arduino into this computer."}
    if len(boards) > 1:
        names = ", ".join(f"{board['board']} on {board['port']}" for board in boards)
        return {**none, "problem": f"More than one Arduino is plugged in ({names}), so it is not clear which one to upload to."}
    board = boards[0]
    platform = ":".join(str(board["fqbn"]).split(":")[:2])
    cores = _listed(tool, "core", "list") or {}
    installed = {core.get("id") for core in cores.get("platforms", []) if core.get("installed_version")}
    if platform not in installed:
        return {**none, **board, "problem": (
            f"The Arduino IDE on this computer has no support installed for the {board['board']} ({platform}). "
            f"In the Arduino IDE open Tools > Board > Boards Manager and install the package for this board.")}
    return {"available": True, **board, "problem": None}


def status() -> dict[str, Any]:
    """Whether a sketch can be uploaded from here, to which board on which port, and if not, why."""
    global _status
    if _status is not None and time.monotonic() - _status[0] < STATUS_GOOD_FOR:
        return _status[1]
    tool = _tool()
    try:
        found = _look(tool) if tool else {"available": False, "board": None, "port": None, "fqbn": None, "problem": NO_TOOL}
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        found = {"available": False, "board": None, "port": None, "fqbn": None,
                 "problem": f"The Arduino tool did not answer ({type(exc).__name__})."}
    _status = (time.monotonic(), found)
    return found


def _said(done: subprocess.CompletedProcess) -> str:
    return "\n".join(part.strip() for part in (done.stdout, done.stderr) if part and part.strip())[-OUTPUT_KEPT:]


def upload(code: str) -> dict[str, Any]:
    """Compile `code` for the student's Arduino and upload it.

    Returns `ok`, the `stage` it reached ('find', 'compile' or 'upload'), the board and port,
    and the tool's own `output` from that stage: the compiler's errors when it did not compile.
    """
    global _status
    _status = None   # look afresh: the board may have been plugged in a moment ago
    found = status()
    result = {"ok": False, "board": found["board"], "port": found["port"]}
    if not found["available"]:
        return {**result, "stage": "find", "output": found["problem"]}
    if len(code) > SKETCH_MAX:
        return {**result, "stage": "compile", "output": "The sketch is too long to upload from here."}
    tool = _tool()
    if not _uploading.acquire(blocking=False):
        return {**result, "stage": "upload", "output": "Another upload is still running."}
    # In edit mode the stand holds the Arduino in reset, and an Arduino in reset takes no
    # upload. It is let go for the upload and held again after, so the sketch starts to run
    # when the student goes to live mode, as the stand means it to.
    held = sensing.board.holds_arduino() and sensing.board.hold_arduino(False)
    if held:
        time.sleep(1.0)   # the Arduino starts up again before the tool looks for it
    try:
        with tempfile.TemporaryDirectory(prefix="workbench-arduino-") as work:
            sketch, build = Path(work) / SKETCH_NAME, Path(work) / "build"
            sketch.mkdir()
            (sketch / f"{SKETCH_NAME}.ino").write_text(code, encoding="utf-8")
            try:
                compiled = _run(tool, "compile", "--fqbn", found["fqbn"], "--build-path", str(build), str(sketch), timeout=COMPILE_TIMEOUT)
            except subprocess.TimeoutExpired:
                return {**result, "stage": "compile", "output": "Compiling took too long and was stopped."}
            if compiled.returncode != 0:
                return {**result, "stage": "compile", "output": _said(compiled)}
            try:
                sent = _run(tool, "upload", "--fqbn", found["fqbn"], "--port", found["port"], "--input-dir", str(build), str(sketch), timeout=UPLOAD_TIMEOUT)
            except subprocess.TimeoutExpired:
                return {**result, "stage": "upload", "output": "The upload took too long and was stopped."}
            return {**result, "ok": sent.returncode == 0, "stage": "upload", "output": _said(sent)}
    finally:
        if held:
            sensing.board.hold_arduino(True)
        _uploading.release()
        _status = None   # the port can change name while a board restarts after an upload
