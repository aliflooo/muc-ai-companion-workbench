# Sample scan results

Real results from the scanner, in the format `scan.py` writes and the backend returns. Use
them to work on the app without a camera.

| File | What was on the bench |
| --- | --- |
| `scan_layout12.json` | A full-size board wired to the Arduino: 8 wires, 2 LEDs, 2 resistors and a potentiometer |
| `scan_layout13.json` | A half-size board with a DC motor plugged in, and its fan and a potentiometer lying on the desk |
| `scan_layout14.json` | The same board with the fan on the motor's shaft, and an LED, a resistor, a potentiometer and jumper wires loose on the desk |
| `scan_layout15.json` | The same bench moved about: the red LED off the board and on the desk, the motor and its fan turned, and a push button on the desk |

Each reading was checked against the real bench.

## Format

At the top:

| Field | Meaning |
| --- | --- |
| `board_found` | `false` means no breadboard was seen, and `parts` and `loose` are empty |
| `board`, `arduino` | Diagnostics: board size, scale, grid fit, camera height, whether the Uno was found. Safe to ignore |
| `parts` | Everything with at least one end plugged in. Also a `fan` on the shaft of a plugged-in motor |
| `loose` | Things lying on the desk, not plugged in |

Each part:

| Field | Meaning |
| --- | --- |
| `type` | `wire`, `led`, `resistor`, `potentiometer`, `motor`, `fan` or `button`. Rarely `cable`, a lead it could not classify. A `button` is only ever in `loose`: one plugged into the board is not read |
| `color` | Colour of the wire or body |
| `pins` | One entry per end: 2, or 3 for a potentiometer. A motor's pins are the far ends of its two leads. A loose part that is not a wire has none, and neither has a fan |
| `confidence` | 0 to 1, set by the least certain pin. Low does not mean wrong |
| `notes` | Plain-text warnings, such as a second pin it could have been |
| `attached_to` | Only on a part mounted on another: `motor` for a fan on a motor's shaft |

Each pin, by its `target`:

| `target` | Other fields |
| --- | --- |
| `breadboard` | `hole`, `net`, and `offset_pitches` (distance from the hole's centre, in hole spacings) |
| `arduino` | `pin`, `net` |
| `free`, `object`, `out of view` | None. The end is not plugged in: it is in the open, under something, or outside the photo |

A potentiometer's pin also has `role`: `wiper` or `end`. A motor's pin has `role`,
`positive` or `negative`, and `lead`, the colour of that lead (red is positive, black is
negative).

## Names

- **Holes:** column `a` to `j` and row 1 to 63, such as `h16`. A half-size board
  (`board.size` is `half`) has rows 1 to 30.
- **Rail holes:** side (`A` beside column a, `J` beside column j), polarity, and position 1
  to 50, such as `A-34`. A half-size board has positions 1 to 25.
- **Arduino pins:** `D0` to `D13`, `A0` to `A5`, `5V`, `3V3`, `VIN`, `AREF`, and `GND1`,
  `GND2`, `GND3` (all ground).

## Using it

`net` is the field that matters: **two pins with the same `net` are electrically
connected.** A net is `row 16 f-j` (five joined holes), `rail A-` (a whole rail) or
`uno:D8`. To check a circuit, treat each part as a link between the nets of its pins.

```python
import json

scan = json.load(open("scan_layout12.json"))
for part in scan["parts"]:
    nets = [pin.get("net", pin["target"]) for pin in part["pins"]]
    print(part["type"], part["color"], nets, part["confidence"])
```

## Not in the file

LED polarity, resistor values and pixel positions. The order of a part's pins carries no
meaning.
