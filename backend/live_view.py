"""The bench camera's live view: the phone's video with the scanner's reading drawn over it.

This is the window of vision/live.py, made into pictures a browser can show. The video is
for showing only. Each reading comes from a full-resolution photo, read in a process of
its own: photo after photo while something on the bench moves, and one every quarter of a
minute while nothing does. A reading takes about ten seconds, so what is drawn can be
that far behind the video.

The camera and the scanner run only while a page is asking. Ten seconds after the last
question both are let go.
"""
import logging
import threading
import time
from typing import Any

from . import scanner

logger = logging.getLogger(__name__)

IDLE_STOP = 10.0            # seconds with nobody asking before the camera and the scanner are let go
RETRY_AFTER = 3.0           # seconds before trying again when the phone does not answer or the view has failed
# The video size asked of the phone, the same as vision/live.py's. It also decides the photos:
# beside this size the phone takes them at 3840x2160, the size the scanner was scored on.
# Beside 1920x1080 video it takes them at 4080x3060 instead.
VIDEO_SIZE = "2560x1440"
CURRENT_WAIT = 30.0         # seconds a question waits for a reading that shows the bench as it is now
NOT_SET_UP = ("No bench camera is set up. Copy vision/config.example.json to vision/config.json "
              "and put in the phone's IP Webcam address.")


class LiveView:
    """One camera and one scanner, shared by every page that is watching."""

    def __init__(self) -> None:
        self._starting = threading.Lock()
        self._drawing = threading.Lock()  # one picture at a time: drawing one keeps a core busy for a moment
        self._thread: threading.Thread | None = None
        self._asked = 0.0                 # when a page last asked for the status or a picture
        self._watch: Any = None           # vision/live.py's Watch while the camera runs
        self._tones: dict[Any, str] = {}
        self._problem: str | None = None  # why there is no camera, in words for the page
        self._pictures: dict[tuple[str, int], tuple[Any, bytes]] = {}

    def _keep_running(self) -> None:
        """Note that a page is asking, and start the camera if it is not running."""
        self._asked = time.time()
        with self._starting:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name="live-view")
                self._thread.start()

    def _wanted(self) -> bool:
        return time.time() - self._asked < IDLE_STOP

    def _run(self) -> None:
        try:
            self._show()
        except scanner.ScannerUnavailable as exc:
            self._problem = str(exc)
            time.sleep(RETRY_AFTER)
        except Exception as exc:  # the next page to ask starts it afresh, after a pause
            logger.exception("The live view stopped")
            self._problem = f"The live view stopped ({type(exc).__name__}: {exc})."
            time.sleep(RETRY_AFTER)

    def _show(self) -> None:
        capture, _, _, _ = scanner._modules()  # also puts vision/ on the path, for the import below
        import live

        if not capture.CONFIG.exists():
            self._problem = NOT_SET_UP
            return
        base_url, zoom = capture.default_source(), capture.default_zoom()
        if not isinstance(base_url, str) or not base_url.startswith("http"):
            self._problem = "The live view needs the phone's IP Webcam address as the source in vision/config.json."
            return
        while True:
            try:
                capture.set_zoom(base_url, zoom)
                capture.set_video_size(base_url, VIDEO_SIZE)
                break
            except (ValueError, KeyError):
                break  # an app version without these settings keeps the zoom and size it has
            except OSError:
                self._problem = f"Can't reach the phone at {base_url}. Is IP Webcam running, and its server started?"
                time.sleep(RETRY_AFTER)
                if not self._wanted():
                    return

        self._problem = None
        self._tones = {live.GREEN: "good", live.AMBER: "busy", live.RED: "bad"}
        watch = live.Watch(base_url, zoom)
        self._watch = watch
        try:
            while self._wanted():
                watch.look(time.time())
                time.sleep(0.005)
        finally:
            self._watch = None
            self._pictures.clear()
            watch.close()

    def status(self) -> dict[str, Any]:
        """What a page says beside the picture. Asking keeps the camera running.

        `video` is whether there are pictures to show, `reading` whether a reading is drawn
        on them, and `session` changes whenever the camera has been started again.
        """
        self._keep_running()
        watch, now = self._watch, time.time()
        if watch is None:
            problem = self._problem
            return {"video": False, "reading": False, "session": None,
                    "tone": "bad" if problem else "busy", "message": problem or "Starting the camera"}
        message, colour = watch.status(now)
        return {"video": watch.live(now), "reading": watch.reading is not None, "session": int(watch.began),
                "tone": self._tones.get(colour, "busy"), "message": message}

    def reading(self, current: bool = False) -> tuple[dict[str, Any], float, bool] | None:
        """The reading now drawn, as (the scanner's result, how many seconds old its photo is,
        whether it shows the bench as it is now).

        The result is detector JSON. None when there is no reading: the camera is not
        running, or no photo has shown the board lately.

        A reading shows the bench as it is now when its photo was taken after the last
        movement on the bench, or after this was asked. With `current`, one that does not
        is not returned at once: a photo is ordered and the answer waits for its reading,
        CURRENT_WAIT seconds at most. That is ten to twenty seconds when something has just
        been moved, and no time when nothing has.
        """
        asked = time.time()
        while True:
            watch = self._watch
            if watch is None:
                return None
            reading, shows_now = watch.reading, watch.shows_now(asked)
            if shows_now or not current or time.time() - asked > CURRENT_WAIT:
                break
            self._asked = time.time()   # the camera stays on while a question waits for it
            if not watch.scanner.busy:
                watch.want_photo()
            time.sleep(0.2)
        if reading is None:
            return None
        return reading.result, max(0.0, time.time() - reading.taken), shows_now

    def picture(self, view: str, width: int, after: Any = None, wait: float = 1.0) -> tuple[Any, bytes] | None:
        """The view as it is now, as (stamp, JPEG bytes). Asking keeps the camera running.

        Waits up to `wait` seconds for a picture newer than the one with the stamp `after`,
        and returns None when none came. `view` is "camera" or "close-up".
        """
        self._keep_running()
        deadline = time.time() + wait
        while True:
            watch = self._watch
            frame = watch.frame if watch is not None else None
            if frame is not None:
                reading = watch.reading
                stamp = (watch.pictures, reading.taken if reading is not None else None)
                if stamp != after:
                    return stamp, self._draw(frame, reading, view, width, stamp)
            if time.time() >= deadline:
                return None
            time.sleep(0.01)

    def _draw(self, frame: Any, reading: Any, view: str, width: int, stamp: Any) -> bytes:
        import cv2
        import live

        with self._drawing:
            made = self._pictures.get((view, width))
            if made is not None and made[0] == stamp:
                return made[1]  # another page watching the same view has just had it made
            size = (width, round(width * frame.shape[0] / frame.shape[1]))
            picture = live.picture_of(frame, reading, view, size=size)
            ok, encoded = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                raise RuntimeError("The picture could not be made into a JPEG.")
            jpeg = encoded.tobytes()
            self._pictures[(view, width)] = (stamp, jpeg)
            return jpeg


view = LiveView()
