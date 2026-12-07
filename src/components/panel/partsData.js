import { DEMO } from '../../state/mode.js';

/** What the Parts card shows in the mock demo: the first prototype's own text for the wrong-resistor example. */
export function mockParts(state) {
  const verified = state.build?.statuses?.[5] === 'done';
  return {
    meta: '12 on table',
    heading: verified ? 'Resistor verified' : 'Needs attention',
    alert: !verified,
    rows: [
      [verified ? '10kΩ — returned to table' : '10kΩ — on board, not needed', '0 / 1'],
      [verified ? '220Ω — on board' : '220Ω — needed on board', '1 / 2'],
    ],
    available: ['LED 1/2', 'jumper 3/5'],
    extras: ['button ×1', 'cap ×1'],
  };
}

// What the card calls each kind of part the scanner can tell is there. It tells kinds of
// part apart, not values: a resistor is a resistor whatever its bands, and an LED whatever
// its colour. A part of kind `other` (a transistor, a diode) it cannot see at all.
const LABELS = {
  arduino: 'Arduino', breadboard: 'breadboard', led: 'LED', resistor: 'resistor', wire: 'jumper',
  potentiometer: 'potentiometer', motor: 'motor', fan: 'fan', button: 'button',
};

/** How many of each kind the reading shows, on the board or lying on the desk. */
function inView(vision) {
  const have = new Map();
  for (const part of [...(vision.parts ?? []), ...(vision.loose ?? [])]) have.set(part.type, (have.get(part.type) ?? 0) + 1);
  return have;
}

/**
 * What the Parts card shows beside the live camera: the parts the session's project needs,
 * against what the scanner sees. `vision` is the scanner's reading (see vision/mock/README.md),
 * or null while there is none; `project` is null until one is picked or planned. Everything
 * in view counts as there to be had, whether it is on the board or lying on the desk.
 */
export function liveParts(vision, project) {
  const have = vision ? inView(vision) : new Map();
  const seen = [...have.values()].reduce((sum, n) => sum + n, 0);
  const meta = vision ? `${seen} in view` : 'no reading';
  const tags = kinds => [...have].filter(([type]) => !kinds.has(type)).map(([type, count]) => `${LABELS[type] ?? type} ×${count}`);
  if (!project) {
    return {
      meta, extrasLabel: 'In view', extras: tags(new Set()),
      note: vision ? 'No project yet. Its parts list will appear here.' : 'No project yet, and no reading from the camera.',
    };
  }
  if (vision) {
    have.set('arduino', vision.arduino?.found ? 1 : 0);
    have.set('breadboard', vision.board_found ? 1 : 0);
  }
  // One line for each kind the project needs: two entries of a kind (two values of resistor) add up
  const needed = new Map();
  const unchecked = [];
  for (const part of project.parts) {
    if (!LABELS[part.kind]) unchecked.push(`${part.name} ×${part.need}`);
    else needed.set(part.kind, { label: needed.has(part.kind) ? LABELS[part.kind] : part.name, need: (needed.get(part.kind)?.need ?? 0) + part.need });
  }
  const lines = [...needed].map(([kind, part]) => ({ ...part, have: have.get(kind) ?? 0 }));
  // In the demo a part the camera does not see is not called out: the need / have list still counts it
  const short = vision && !DEMO ? lines.filter(part => part.have < part.need) : [];
  return {
    meta,
    heading: short.length ? 'Needs attention' : null,
    alert: true,
    rows: short.map(part => [`${part.label} — ${part.have ? `needs ${part.need}, ${part.have} in view` : 'needed, none in view'}`, `${part.need} / ${part.have}`]),
    available: lines.map(part => `${part.label} ${part.need}/${vision ? part.have : '–'}`),
    unchecked,
    extras: tags(new Set([...needed.keys(), 'arduino', 'breadboard'])),
    note: vision ? null : 'Waiting for the camera to read the bench.',
  };
}
