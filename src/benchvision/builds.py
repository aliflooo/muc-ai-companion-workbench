"""Reference builds, step by step. Each step places one part in known holes.

Following one of these while photographing each step gives a labelled test session,
and the same format can serve as the plan the guidance agent checks against.
"""

from __future__ import annotations

from .layout import PlacedPart

BUILDS: dict[str, list[PlacedPart]] = {
    # D13 -> resistor -> LED -> GND
    "blink": [
        PlacedPart("wire", ("uno:D13", "b10"), "green"),
        PlacedPart("resistor", ("c10", "c15")),
        PlacedPart("led", ("d15", "d16"), "red"),
        PlacedPart("wire", ("b16", "uno:GND1"), "black"),
    ],
    # A button with a pull-down resistor on D2, and an LED on D13.
    "button": [
        PlacedPart("wire", ("uno:5V", "B+:1"), "red"),
        PlacedPart("wire", ("uno:GND2", "B-:1"), "black"),
        PlacedPart("button", ("e10", "f10", "e12", "f12")),
        PlacedPart("wire", ("B+:8", "a10"), "red"),
        PlacedPart("resistor", ("a12", "B-:10")),
        PlacedPart("wire", ("b12", "uno:D2"), "blue"),
        PlacedPart("wire", ("uno:D13", "a20"), "green"),
        PlacedPart("resistor", ("b20", "b25")),
        PlacedPart("led", ("c25", "c26"), "yellow"),
        PlacedPart("wire", ("a26", "B-:20"), "black"),
    ],
    # Three LEDs on separate pins, with parts close together and wires crossing.
    "traffic": [
        PlacedPart("wire", ("uno:GND3", "T-:1"), "black"),
        PlacedPart("wire", ("uno:D9", "j8"), "orange"),
        PlacedPart("resistor", ("i8", "i12")),
        PlacedPart("led", ("h12", "h13"), "red"),
        PlacedPart("wire", ("uno:D10", "j15"), "purple"),
        PlacedPart("resistor", ("i15", "i19")),
        PlacedPart("led", ("h19", "h20"), "yellow"),
        PlacedPart("wire", ("uno:D11", "j22"), "blue"),
        PlacedPart("resistor", ("i22", "i26")),
        PlacedPart("led", ("h26", "h27"), "green"),
        PlacedPart("wire", ("g13", "T-:10"), "black"),
        PlacedPart("wire", ("g20", "T-:15"), "black"),
        PlacedPart("wire", ("g27", "T-:21"), "black"),
    ],
}


def expected_parts(build: str) -> list[dict]:
    """A build in the format BoardState.verify() takes."""
    out = []
    for part in BUILDS[build]:
        item = {"type": part.type, "between": list(part.between)}
        if part.type in ("wire", "led"):
            item["color"] = part.color
        out.append(item)
    return out
