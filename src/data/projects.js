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
// sensing breadboard measures. Power comes from the + and − rails on either side, which the
// stand feeds from the Arduino's 5V and GND and the sensing breadboard switches: the 5V socket
// itself holds the stand's wire. The Arduino stays plugged in: the stand's green LED means edit
// mode (rails off, parts may be changed) and its red LED live mode (rails on, hands off), and
// the orange button switches. The assistant is told the same (SYSTEM_PROMPT in backend/main.py).

const ARDUINO = { name: 'Arduino Uno with USB cable', kind: 'arduino', need: 1, note: '' };
const BREADBOARD = { name: 'Breadboard', kind: 'breadboard', need: 1, note: '' };
const EDIT_MODE = { title: 'Check the green LED', detail: 'Make sure the green LED on the stand is lit: that is edit mode, and the rails are off. If the red LED is lit, press the orange button first. Never change a part or a wire while the LED is red.' };

export const PRESETS = [
  {
    id: 'blink',
    title: 'Blink an LED',
    blurb: 'The Arduino switches one LED on and off. The usual first project.',
    goal: 'Make an LED blink once a second from Arduino pin 13, with a 220Ω resistor keeping its current safe.',
    steps: [
      EDIT_MODE,
      { title: 'Place the LED', detail: 'Push the LED’s long leg into e3 and its short leg into e4. The long leg is the + side.' },
      { title: 'Add the 220Ω resistor', detail: 'Put the resistor (red, red, brown) from c4 to c8. It shares row 4 with the LED’s short leg.' },
      { title: 'Wire pin 13 to the LED', detail: 'Run a jumper from Arduino pin 13 to a3, the row of the LED’s long leg.' },
      { title: 'Wire the resistor to ground', detail: 'Run a jumper from a8 to a − rail, either one. In live mode the stand joins the − rails to the Arduino’s GND. Do not run it to a GND pin on the Arduino itself: that goes around the stand’s switch, and the board then cannot measure the circuit.' },
      { title: 'Upload Blink', detail: 'The Blink sketch turns pin 13 on for a second and off for a second. The assistant can upload it to the Arduino for you, or go through the code with you first. To do it by hand: in the Arduino IDE open File > Examples > 01.Basics > Blink, choose the board and port under Tools, and press Upload.' },
      { title: 'Go live and check the blink', detail: 'Press the orange button on the stand, or Power on on the Board readings card, and wait for the red LED (live mode): the Arduino only runs its sketch then. The LED is on for a second, then off for a second. To change the speed, change both `delay(1000)` values and upload again.' },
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
      EDIT_MODE,
      { title: 'Find the powered rails', detail: 'No jumpers for power: the stand already feeds the + and − rails on both sides of the board from the Arduino’s 5V and GND, through the sensing breadboard. They are off while the green LED is lit. Use whichever + and − rail is nearer.' },
      { title: 'Wire the potentiometer', detail: 'Push its three legs into three different rows on the f to j side of the board, anywhere in rows 1 to 8. Jumper one outer leg’s row to the + rail, the other outer leg’s row to the − rail, and the middle leg’s row to Arduino pin A0.' },
      { title: 'Place the transistor', detail: 'Push the NPN transistor’s three legs into e1, e2 and e3. On a PN2222A with its flat face toward you they are emitter, base, collector from left to right. Other types differ, so look up the part number.' },
      { title: 'Wire the transistor', detail: 'Jumper the emitter’s row to the − rail. Put the 220Ω resistor from the base’s row to c6, and a jumper from a6 to Arduino pin 9.' },
      { title: 'Connect the motor', detail: 'Push the fan onto the motor’s shaft. Put the motor’s red lead in the + rail and its black lead in the collector’s row.' },
      { title: 'Add the diode', detail: 'Put the diode across the motor: its striped end in the + rail, its other end in the collector’s row. It takes the voltage kick when the motor switches off.' },
      { title: 'Upload and go live', detail: 'The sketch has `pinMode(9, OUTPUT);` in setup and `analogWrite(9, analogRead(A0) / 4);` in loop. The assistant can upload it to the Arduino for you, or go through the code with you first. Then press the orange button on the stand, or Power on on the Board readings card, so the red LED is lit (live mode).' },
      { title: 'Turn the knob', detail: 'The fan speeds up as you turn the knob. It needs about a third of the way before it starts. If the Arduino resets when the fan starts, the motor is asking too much of USB power. If the stand switches the rails off by itself, the motor drew more than the board’s 300 mA limit.' },
    ],
    parts: [
      ARDUINO, BREADBOARD,
      { name: 'DC motor', kind: 'motor', need: 1, note: 'small 3 to 6 V motor with red and black leads' },
      { name: 'Fan blade', kind: 'fan', need: 1, note: 'pushes onto the motor’s shaft' },
      { name: 'Potentiometer', kind: 'potentiometer', need: 1, note: '10kΩ' },
      { name: 'NPN transistor', kind: 'other', need: 1, note: 'PN2222A or similar' },
      { name: 'Diode', kind: 'other', need: 1, note: '1N4001 or 1N4007' },
      { name: '220Ω resistor', kind: 'resistor', need: 1, note: 'red, red, brown; 330Ω works too' },
      { name: 'Jumper wires', kind: 'wire', need: 5, note: '' },
    ],
  },
  {
    id: 'basics',
    title: 'Learn the basics',
    blurb: 'New to this? Meet the breadboard and the Arduino, then try resistors in series and LEDs in parallel.',
    goal: 'Learn how a breadboard and an Arduino work by lighting an LED, then seeing what series and parallel do to a circuit.',
    steps: [
      { title: 'Look at the breadboard', detail: 'No wiring yet. Each numbered row has two groups of five holes, a to e and f to j. The five holes of a group are joined inside the board, and the gap down the middle keeps the two groups apart. The long + and − rails along the edges are each joined along their length.' },
      { title: 'Find the powered rails', detail: 'No jumpers for power: the stand already feeds the + and − rails on both sides of the board from the Arduino’s 5V and GND, through the sensing breadboard. Check that the green LED on the stand is lit (edit mode) before you wire: the rails are off then. Never change a part or a wire while the red LED is lit.' },
      { title: 'Build one LED circuit', detail: 'Put a 220Ω resistor from the + rail beside column j to j3. Push an LED’s long leg into h3 and its short leg into h4. Run a jumper from j4 to the − rail.' },
      { title: 'Go live', detail: 'Press the orange button on the stand, or Power on on the Board readings card, so the red LED is lit (live mode). Your LED lights: current runs from 5V through the resistor and the LED to GND. The resistor holds it to around 10 mA. Without it the LED would burn out.' },
      { title: 'Series: add a resistor', detail: 'Press the orange button and wait for the green LED (edit mode). Move the resistor’s end from j3 to j7, and put the second 220Ω from i7 to i3, so the two are in one line. Go live again: the LED is dimmer, because resistances in series add up (440Ω) and the current halves.' },
      { title: 'Parallel: add an LED', detail: 'Press the orange button and wait for the green LED (edit mode). Take the second resistor out and move the first one’s end back to j3. Now build a second branch: that resistor from the + rail to j6, the second LED’s long leg in h6 and short leg in h7, a jumper from j7 to the − rail. Go live again: both light fully, because each branch gets the whole 5 V. Pull one LED out and the other stays lit.' },
      { title: 'Let the Arduino switch it', detail: 'Press the orange button and wait for the green LED (edit mode). Take the second LED out. Pull the first resistor’s end out of the + rail and push it into j8, then run a jumper from Arduino pin 13 to h8. Go live again and upload the Blink sketch: the assistant can do it for you, or use File > Examples > 01.Basics > Blink in the Arduino IDE. The LED blinks: pin 13 now feeds the resistor, switching its 5 V on and off.' },
    ],
    parts: [
      ARDUINO, BREADBOARD,
      { name: 'LEDs', kind: 'led', need: 2, note: 'any colours; the long leg is +' },
      { name: '220Ω resistors', kind: 'resistor', need: 2, note: 'red, red, brown' },
      { name: 'Jumper wires', kind: 'wire', need: 3, note: '' },
    ],
  },
];
