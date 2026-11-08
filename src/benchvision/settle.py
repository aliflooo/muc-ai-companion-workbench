"""Decide when the scene has stopped moving, so analysis runs once per change."""

from __future__ import annotations

from typing import Callable

import cv2
import numpy as np


class SettleGate:
    """Reports True once each time the picture has been still for long enough.

    hand_detector, if given, takes a frame and returns True when hands are visible.
    """

    def __init__(
        self,
        still_seconds: float = 0.8,
        motion_threshold: float = 1.5,
        hand_detector: Callable[[np.ndarray], bool] | None = None,
    ) -> None:
        self.still_seconds = still_seconds
        self.motion_threshold = motion_threshold
        self.hand_detector = hand_detector
        self._previous: np.ndarray | None = None
        self._still_since: float | None = None
        self._fired = False

    @property
    def still(self) -> bool:
        """Whether the last frame matched the one before it."""
        return self._still_since is not None

    def update(self, frame: np.ndarray, timestamp: float) -> bool:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (320, max(1, 320 * gray.shape[0] // gray.shape[1])), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (5, 5), 0).astype(np.float32)
        moving = True
        if self._previous is not None:
            moving = float(np.abs(small - self._previous).mean()) > self.motion_threshold
        self._previous = small
        if not moving and self.hand_detector is not None and self.hand_detector(frame):
            moving = True
        if moving:
            self._still_since = None
            self._fired = False
            return False
        if self._still_since is None:
            self._still_since = timestamp
        if not self._fired and timestamp - self._still_since >= self.still_seconds:
            self._fired = True
            return True
        return False
