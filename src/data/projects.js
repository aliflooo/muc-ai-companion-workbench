// The projects a new session offers. Each one's plan is written out here, so picking it
// needs no assistant and gives the same steps and parts every time.
//
// A step has a short `title` for the step list and a `detail` that says exactly what to do.
// A part's `kind` is what the bench camera's scanner calls it (led, resistor, wire,
// potentiometer, motor, fan, button, arduino, breadboard), or `other` for something the
// scanner cannot tell is there.
//
// Holes are named as printed on the board: a letter for the column and a number for the
// row. Every hole is in rows 1 to 8: on the bench only those rows are in use, the ones the
// sensing breadboard measures. The assistant is told the same (SYSTEM_PROMPT in backend/main.py).

const ARDUINO = { name: 'Arduino Uno with USB cable', kind: 'arduino', need: 1, note: '' };
const BREADBOARD = { name: 'Breadboard', kind: 'breadboard', need: 1, note: '' };
const UNPLUG = { title: 'Unplug the Arduino', detail: 'Start with the USB cable unplugged, so nothing has power while you wire.' };

export const PRESETS = [
  {
    id: 'blink',
    title: 'Blink an LED',
    blurb: 'The Arduino switches one LED on and off. The usual first project.',
    goal: 'Make an LED blink once a second from Arduino pin 13, with a 220Ω resistor keeping its current safe.',
    steps: [
      UNPLUG,
      { title: 'Place the LED', detail: 'Push the LED’s long leg into e3 and its short leg into e4. The long leg is the + side.' },
      { title: 'Add the 220Ω resistor', detail: 'Put the resistor (red, red, brown) from c4 to c8. It shares row 4 with the LED’s short leg.' },
      { title: 'Wire pin 13 to the LED', detail: 'Run a jumper from Arduino pin 13 to a3, the row of the LED’s long leg.' },
      { title: 'Wire the resistor to GND', detail: 'Run a jumper from a8 to one of the Arduino’s GND pins.' },
      { title: 'Plug in and upload Blink', detail: 'Plug in the USB cable. In the Arduino IDE open File > Examples > 01.Basics > Blink, choose the board and port under Tools, and press Upload.' },
      { title: 'Check the blink', detail: 'The LED is on for a second, then off for a second. To change the speed, change both `delay(1000)` values and upload again.' },
    ],
    parts: [
      ARDUINO, BREADBOARD,
      { name: 'LED', kind: 'led', need: 1, note: 'any colour; the long leg is +' },
      { name: '220Ω resistor', kind: 'resistor', need: 1, note: 'red, red, brown' },
      { name: 'Jumper wires', kind: 'wire', need: 2, note: '' },
    ],
  },
  {
    id: 'fan',
    title: 'Spin a fan',
    blurb: 'A potentiometer sets how fast a small motor turns its fan.',
    goal: 'Turn a knob to set the speed of a small DC motor and fan: the Arduino reads the potentiometer and drives the motor through a transistor.',
    steps: [
      UNPLUG,
      { title: 'Power the rails', detail: 'Run a jumper from the Arduino’s 5V pin to the + rail and one from a GND pin to the − rail. Use the two rails along the same edge of the board for the whole build.' },
      { title: 'Wire the potentiometer', detail: 'Push its three legs into three different rows on the f to j side of the board, anywhere in rows 1 to 8. Jumper one outer leg’s row to the + rail, the other outer leg’s row to the − rail, and the middle leg’s row to Arduino pin A0.' },
      { title: 'Place the transistor', detail: 'Push the NPN transistor’s three legs into e1, e2 and e3. On a PN2222A with its flat face toward you they are emitter, base, collector from left to right. Other types differ, so look up the part number.' },
      { title: 'Wire the transistor', detail: 'Jumper the emitter’s row to the − rail. Put the 220Ω resistor from the base’s row to c6, and a jumper from a6 to Arduino pin 9.' },
      { title: 'Connect the motor', detail: 'Push the fan onto the motor’s shaft. Put the motor’s red lead in the + rail and its black lead in the collector’s row.' },
      { title: 'Add the diode', detail: 'Put the diode across the motor: its striped end in the + rail, its other end in the collector’s row. It takes the voltage kick when the motor switches off.' },
      { title: 'Plug in and upload', detail: 'Plug in the USB cable and upload a sketch with `pinMode(9, OUTPUT);` in setup and `analogWrite(9, analogRead(A0) / 4);` in loop.' },
      { title: 'Turn the knob', detail: 'The fan speeds up as you turn the knob. It needs about a third of the way before it starts. If the Arduino resets when the fan starts, the motor is asking too much of USB power.' },
    ],
    parts: [
      ARDUINO, BREADBOARD,
      { name: 'DC motor', kind: 'motor', need: 1, note: 'small 3 to 6 V motor with red and black leads' },
      { name: 'Fan blade', kind: 'fan', need: 1, note: 'pushes onto the motor’s shaft' },
      { name: 'Potentiometer', kind: 'potentiometer', need: 1, note: '10kΩ' },
      { name: 'NPN transistor', kind: 'other', need: 1, note: 'PN2222A or similar' },
      { name: 'Diode', kind: 'other', need: 1, note: '1N4001 or 1N4007' },
      { name: '220Ω resistor', kind: 'resistor', need: 1, note: 'red, red, brown; 330Ω works too' },
      { name: 'Jumper wires', kind: 'wire', need: 7, note: '' },
    ],
  },
  {
    id: 'basics',
    title: 'Learn the basics',
    blurb: 'New to this? Meet the breadboard and the Arduino, then try resistors in series and LEDs in parallel.',
    goal: 'Learn how a breadboard and an Arduino work by lighting an LED, then seeing what series and parallel do to a circuit.',
    steps: [
      { title: 'Look at the breadboard', detail: 'No wiring yet. Each numbered row has two groups of five holes, a to e and f to j. The five holes of a group are joined inside the board, and the gap down the middle keeps the two groups apart. The long + and − rails along the edges are each joined along their length.' },
      { title: 'Power the rails', detail: 'With the USB cable unplugged, run a jumper from the Arduino’s 5V pin to the + rail next to column a, and one from a GND pin to the − rail beside it.' },
      { title: 'Build one LED circuit', detail: 'Put a 220Ω resistor from the + rail to a3. Push an LED’s long leg into c3 and its short leg into c4. Run a jumper from a4 to the − rail.' },
      { title: 'Plug in the Arduino', detail: 'Plug in the USB cable. The LED lights: current runs from 5V through the resistor and the LED to GND. The resistor holds it to around 10 mA. Without it the LED would burn out.' },
      { title: 'Series: add a resistor', detail: 'Unplug. Move the resistor’s end from a3 to a7, and put the second 220Ω from c7 to c3, so the two are in one line. Plug in: the LED is dimmer, because resistances in series add up (440Ω) and the current halves.' },
      { title: 'Parallel: add an LED', detail: 'Unplug. Take the second resistor out and move the first one’s end back to a3. Now build a second branch: that resistor from the + rail to a6, the second LED’s long leg in c6 and short leg in c7, a jumper from a7 to the − rail. Plug in: both light fully, because each branch gets the whole 5 V. Pull one LED out and the other stays lit.' },
      { title: 'Let the Arduino switch it', detail: 'Unplug. Take the second LED out, and move the jumper from the Arduino’s 5V pin to pin 13. Plug in and upload File > Examples > 01.Basics > Blink. The LED blinks: pin 13 now switches the 5 V on and off.' },
    ],
    parts: [
      ARDUINO, BREADBOARD,
      { name: 'LEDs', kind: 'led', need: 2, note: 'any colours; the long leg is +' },
      { name: '220Ω resistors', kind: 'resistor', need: 2, note: 'red, red, brown' },
      { name: 'Jumper wires', kind: 'wire', need: 4, note: '' },
    ],
  },
];
