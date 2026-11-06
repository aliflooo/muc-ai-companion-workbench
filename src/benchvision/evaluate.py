"""Score a run against known answers, for synthetic and real labelled sessions alike."""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Iterable

from .builds import BUILDS, expected_parts
from .layout import PlacedPart, Workspace, make_workspace
from .state import Part
from .synth import SyntheticBench, overhead_camera
from .vision import BenchVision


@dataclass
class Score:
    parts: int = 0
    found: int = 0  # all leads on the right electrical nodes
    exact: int = 0  # all leads in exactly the right holes
    type_right: int = 0
    color_right: int = 0
    verify_pass: int = 0
    verify_unsure: int = 0
    verify_fail: int = 0
    wrong_placements: int = 0
    wrong_passed: int = 0  # a misplaced part that verify() wrongly accepted
    wrong_unsure: int = 0
    observe_seconds: list[float] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)

    def add(self, other: "Score") -> None:
        for name in (
            "parts", "found", "exact", "type_right", "color_right", "verify_pass",
            "verify_unsure", "verify_fail", "wrong_placements", "wrong_passed", "wrong_unsure",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.observe_seconds.extend(other.observe_seconds)
        self.misses.extend(other.misses)

    def summary(self) -> dict:
        total = max(self.parts, 1)
        wrong = max(self.wrong_placements, 1)
        times = sorted(self.observe_seconds)
        return {
            "parts": self.parts,
            "right_nodes": round(self.found / total, 3),
            "exact_holes": round(self.exact / total, 3),
            "right_type": round(self.type_right / total, 3),
            "right_color": round(self.color_right / total, 3),
            "correct_step_passed": round(self.verify_pass / total, 3),
            "correct_step_unsure": round(self.verify_unsure / total, 3),
            "correct_step_failed": round(self.verify_fail / total, 3),
            "wrong_placements": self.wrong_placements,
            "wrong_step_passed": round(self.wrong_passed / wrong, 3),
            "wrong_step_unsure": round(self.wrong_unsure / wrong, 3),
            "median_seconds_per_frame": round(times[len(times) // 2], 2) if times else None,
        }


def score_step(ws: Workspace, truth: PlacedPart, added: list[Part], verify_result: dict) -> Score:
    """Compare what one step added against the part that was really placed."""
    score = Score(parts=1)
    wanted_nets = {ws.net(t) for t in truth.between}
    wanted_exact = set(truth.between)
    if len(added) == 1:
        part = added[0]
        placed = [lead.at for lead in part.leads]
        score.found = int({ws.net(t) for t in placed} == wanted_nets)
        score.exact = int(set(placed) == wanted_exact)
        score.type_right = int(part.type == truth.type)
        score.color_right = int(part.color == truth.color)
        if not score.found or not score.type_right:
            score.misses.append(f"{truth.type} {truth.between}: read as {part.type} at {placed}")
    else:
        got = [(p.type, [lead.at for lead in p.leads]) for p in added]
        score.misses.append(f"{truth.type} {truth.between}: found {len(added)} parts {got}")
    status = verify_result["status"]
    score.verify_pass = int(status == "pass")
    score.verify_unsure = int(status == "unsure")
    score.verify_fail = int(status == "fail")
    return score


def one_row_off(ws: Workspace, part: PlacedPart, occupied: set[str]) -> PlacedPart | None:
    """The same part with its last breadboard lead one row further along, if that hole exists."""
    for index in range(len(part.between) - 1, -1, -1):
        terminal = part.between[index]
        if ws.terminals[terminal].group != "board":
            continue
        moved = f"{terminal[0]}{int(terminal[1:]) + 1}"
        if moved in ws.terminals and moved not in occupied and moved not in part.between:
            between = list(part.between)
            between[index] = moved
            return PlacedPart(part.type, tuple(between), part.color)
    return None


def run_build(
    ws: Workspace,
    build: str,
    camera,
    seed: int = 3,
    test_wrong: bool = False,
    use_mat: bool = False,
    assumed_hfov: float = 65.0,
) -> Score:
    """Build it step by step. Optionally try a misplaced version of each step first."""
    parts = BUILDS[build]
    expected = expected_parts(build)
    bench = SyntheticBench(ws, seed=seed, show_mat=use_mat)
    vision = BenchVision(ws) if use_mat else BenchVision(hfov_deg=assumed_hfov)
    vision.calibrate(bench.render([], camera))
    score = Score()
    for step, part in enumerate(parts):
        if test_wrong and part.type in ("wire", "resistor"):
            wrong = one_row_off(ws, part, set(t for p in parts[:step] for t in p.between))
            if wrong is not None:
                saved_state, saved_previous = copy.copy(vision.state.parts), vision.previous
                saved_counts = copy.copy(vision.state._counts)
                vision.observe(bench.render(parts[:step] + [wrong], camera))
                status = vision.verify(expected[step])["status"]
                score.wrong_placements += 1
                score.wrong_passed += int(status == "pass")
                score.wrong_unsure += int(status == "unsure")
                vision.state.parts, vision.previous = saved_state, saved_previous
                vision.state._counts = saved_counts
        frame = bench.render(parts[: step + 1], camera)
        started = time.perf_counter()
        observation = vision.observe(frame)
        score.observe_seconds.append(time.perf_counter() - started)
        score.add(score_step(ws, part, observation.added, vision.verify(expected[step])))
    return score


SYNTHETIC_CAMERAS = {
    "close wide lens, 1080p": dict(hfov_deg=65),
    "further away, 1080p": dict(hfov_deg=35),
    "close wide lens, 4K": dict(hfov_deg=65, width=3840, height=2160),
    "off-centre and tilted": dict(hfov_deg=50, tilt_deg=(2, -2, 1), offset=(10, -6)),
}


def run_synthetic(
    board: str = "half",
    builds: Iterable[str] | None = None,
    test_wrong: bool = True,
    use_mat: bool = False,
    cameras: dict | None = None,
):
    """Every build on every synthetic camera. Yields (camera name, summary, misses) as it goes."""
    ws = make_workspace(board)
    for name, setup in (cameras or SYNTHETIC_CAMERAS).items():
        setup = dict(setup)
        assumed_hfov = setup.pop("assumed_hfov", setup.get("hfov_deg", 65.0))
        total = Score()
        camera = overhead_camera(ws, **setup)
        for build in builds or BUILDS:
            total.add(run_build(ws, build, camera, test_wrong=test_wrong, use_mat=use_mat, assumed_hfov=assumed_hfov))
        yield name, total.summary(), total.misses
