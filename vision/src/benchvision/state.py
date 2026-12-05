"""What is on the board right now, and how it compares to what should be there."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .layout import Workspace

# Below this confidence a reading is reported as unsure instead of pass or fail.
MIN_CONFIDENT = 0.5

_ID_PREFIX = {"wire": "w", "resistor": "r", "led": "l", "button": "b"}


@dataclass
class Lead:
    at: str
    conf: float


@dataclass
class Part:
    id: str
    type: str
    color: str
    leads: list[Lead]
    type_conf: float = 1.0
    mask: Any = field(default=None, repr=False, compare=False)

    @property
    def conf(self) -> float:
        return min((lead.conf for lead in self.leads), default=0.0)

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "type": self.type,
            "type_conf": round(self.type_conf, 2),
            "color": self.color,
            "leads": [{"at": lead.at, "conf": round(lead.conf, 2)} for lead in self.leads],
        }


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, item: str) -> str:
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a: str, b: str) -> None:
        self.parent[self.find(a)] = self.find(b)


class BoardState:
    def __init__(self, workspace: Workspace) -> None:
        self.ws = workspace
        self.parts: dict[str, Part] = {}
        self._counts: dict[str, int] = {}

    def add(self, type_: str, color: str, leads: list[Lead], type_conf: float = 1.0, mask=None) -> Part:
        prefix = _ID_PREFIX.get(type_, "u")
        self._counts[prefix] = self._counts.get(prefix, 0) + 1
        part = Part(f"{prefix}{self._counts[prefix]}", type_, color, leads, type_conf, mask)
        self.parts[part.id] = part
        return part

    def remove(self, part_id: str) -> None:
        self.parts.pop(part_id, None)

    def copy(self) -> "BoardState":
        other = BoardState(self.ws)
        other.parts = dict(self.parts)
        other._counts = dict(self._counts)
        return other

    @property
    def occupied(self) -> set[str]:
        return {lead.at for part in self.parts.values() for lead in part.leads}

    def _merged_nets(self) -> _UnionFind:
        """Wires join electrical nodes; other parts sit between them."""
        nets = _UnionFind()
        for part in self.parts.values():
            if part.type == "wire" and len(part.leads) == 2:
                nets.union(self.ws.net(part.leads[0].at), self.ws.net(part.leads[1].at))
        return nets

    def nets(self) -> list[list[str]]:
        """Occupied terminals grouped by the electrical node they share."""
        merged = self._merged_nets()
        groups: dict[str, set[str]] = {}
        for at in self.occupied:
            groups.setdefault(merged.find(self.ws.net(at)), set()).add(at)
        return sorted((sorted(g) for g in groups.values()), key=lambda g: g[0])

    def short_circuits(self) -> list[str]:
        """Power and ground joined by wires alone."""
        merged = self._merged_nets()
        ground = merged.find("uno:GND")
        problems = []
        for supply in ("uno:5V", "uno:3V3", "uno:VIN"):
            if merged.find(supply) == ground:
                problems.append(f"{supply} is wired directly to ground")
        return problems

    def to_json(self) -> dict:
        return {
            "components": [part.to_json() for part in self.parts.values()],
            "nets": self.nets(),
            "shorts": self.short_circuits(),
        }

    def verify(self, expected: dict) -> dict:
        """Check one expected part: {"type": ..., "between": [terminal, ...], "color": ...}.

        Holes in the same breadboard strip count as the same place, because they are
        electrically identical. Returns status "pass", "fail" or "unsure".
        """
        wanted = _net_set(self.ws, expected["between"])
        same_type = [p for p in self.parts.values() if p.type == expected["type"]]
        for part in same_type:
            if _net_set(self.ws, (lead.at for lead in part.leads)) == wanted:
                if part.conf < MIN_CONFIDENT:
                    return _result("unsure", part, "The part looks right, but the reading is uncertain.")
                note = "Found in the expected place."
                want_color = expected.get("color")
                if want_color and want_color != part.color:
                    note += f" It looks {part.color} rather than {want_color}, which doesn't affect the circuit."
                return _result("pass", part, note)
        for part in self.parts.values():
            if part.type != expected["type"] and _net_set(self.ws, (lead.at for lead in part.leads)) == wanted:
                return _result("unsure", part, f"Something is in the right place, but it looks like a {part.type}.")
        # Most leads in the right places first; among equals, a part read uncertainly could be
        # the right one misread, so it counts as the closer match.
        best = max(
            same_type,
            key=lambda p: (len(wanted & _net_set(self.ws, (lead.at for lead in p.leads))), -p.conf),
            default=None,
        )
        if best is None:
            return {"status": "fail", "part": None, "reason": f"No {expected['type']} found on the board."}
        placed = ", ".join(lead.at for lead in best.leads)
        if best.conf < MIN_CONFIDENT:
            return _result("unsure", best, f"Closest match reads as {placed}, but the reading is uncertain.")
        wanted_text = ", ".join(expected["between"])
        return _result("fail", best, f"Expected {wanted_text}, but the closest {best.type} is at {placed}.")


def _net_set(ws: Workspace, terminals: Iterable[str]) -> set[str]:
    return {ws.net(t) for t in terminals}


def _result(status: str, part: Part, reason: str) -> dict:
    return {"status": status, "part": part.to_json(), "reason": reason}
