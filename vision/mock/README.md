# Mock scan result

`scan_layout12.json` is the scanner's real output for one photo (`captures/layout12_d.jpg`), in the format `scan.py` writes. Every pin in it matches the board as built.

`scan_layout13.json` (2026-12-05) is the output for a half-size board with a DC motor plugged in, and a fan and a potentiometer lying on the desk (`captures/layout13_b.jpg`). Jason confirmed its reading the same day.

`scan_layout14.json` (2026-12-05) is the same board with the fan on the motor's shaft, and an LED, a resistor, a potentiometer and some jumper wires lying loose on the desk (`captures/layout14_g.jpg`). The board's reading is the one Jason confirmed for layout 13; Jason confirmed that reading too, loose things included.

`scan_layout15.json` (2026-12-05) is the same bench moved about: the red LED taken off the board and laid on the desk, the motor and its fan turned, and a push button on the desk (`captures/layout15_e.jpg`). Jason confirmed its reading the same day.

## Layout

| Field | Meaning |
|---|---|
| `board_found` | `false` means no breadboard was seen, and `parts` and `loose` are empty |
| `board`, `arduino` | Diagnostics (board size, scale, grid fit, camera height, whether the Uno was found). Safe to ignore |
| `parts` | Everything with at least one end plugged in. Since 2026-12-05 also a `fan` on the shaft of a plugged-in motor: it has no pins, and `attached_to` is `motor` |
| `loose` | Things lying on the desk, not plugged in: wires, and since 2026-12-05 a `motor`, a `fan`, a `potentiometer`, an `led`, a `resistor` or a `button` (these have no pins) |

Each part:

| Field | Meaning |
|---|---|
| `type` | `wire`, `led`, `resistor`, `potentiometer`, `motor`, `fan` or `button` (rarely `cable`: a lead it could not classify). A `button` is only reported lying on the desk, in `loose`: one plugged into the board is not read yet |
| `color` | Colour of the wire or body |
| `pins` | One entry per end: 2, or 3 for a potentiometer. A motor's pins are the far ends of its two leads. A part in `loose` that is not a wire has none |
| `confidence` | 0 to 1, set by the least certain pin. Low does not mean wrong |
| `notes` | Plain-text warnings, e.g. a second pin it could have been |
| `attached_to` | Only on a part that is mounted on another: `motor` for a fan on a motor's shaft. Absent otherwise |

Each pin, by `target`:

| `target` | Other fields |
|---|---|
| `breadboard` | `hole`, `net`, `offset_pitches` (distance from the hole's centre, in hole spacings) |
| `arduino` | `pin`, `net` |
| `free`, `object`, `out of view` | None: the end is not plugged in (in the open, under something, or outside the photo) |

A potentiometer pin also has `role`: `wiper` or `end`. A motor pin has `role`: `positive` or `negative`, and `lead`: the colour of that lead (`red` is positive, `black` is negative).

## Names

- **Holes:** column `a` to `j` plus row 1 to 63, e.g. `h16`. A half-size board (`board.size` is `half`) has rows 1 to 30.
- **Rail holes:** side (`A` beside column a, `J` beside column j), polarity, position 1 to 50, e.g. `A-34` (1 to 25 on a half-size board).
- **Arduino pins:** `D0` to `D13`, `A0` to `A5`, `5V`, `3V3`, `VIN`, `AREF`, and `GND1`, `GND2`, `GND3` (all ground).

## Using it

`net` is the key field: **two pins with the same `net` are electrically connected.** Nets are `row 16 f-j` (five joined holes), `rail A-` (a whole rail) or `uno:D8`. To check a circuit, treat each part as a link between the nets of its pins.

```python
import json

scan = json.load(open("scan_layout12.json"))
for part in scan["parts"]:
    nets = [pin.get("net", pin["target"]) for pin in part["pins"]]
    print(part["type"], part["color"], nets, part["confidence"])
```

## Not in the file

LED polarity, resistor values, and pixel positions. The order of a part's pins carries no meaning.
