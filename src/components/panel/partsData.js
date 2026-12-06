import { LAB3 } from '../../data/lab.js';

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

// What the scanner calls each part the lab asks for. It tells kinds of part apart, not
// values: a resistor is a resistor whatever its bands, and an LED whatever its colour.
const SCANNED_AS = {
  led: { type: 'led', label: 'LED' },
  220: { type: 'resistor', label: 'resistor' },
  jumper: { type: 'wire', label: 'jumper' },
};
const NEEDED = LAB3.parts.map(part => ({ ...SCANNED_AS[part.id], need: part.need }));

/**
 * What the Parts card shows beside the live camera: the parts the scanner sees, against
 * what the lab needs. `vision` is the scanner's reading (see vision/mock/README.md), or
 * null while there is none. Everything in view counts as there to be had, whether it is
 * on the board or lying on the desk.
 */
export function liveParts(vision) {
  if (!vision) return { meta: 'no reading', note: 'Waiting for the camera to read the bench.' };
  const seen = [...(vision.parts ?? []), ...(vision.loose ?? [])];
  const have = new Map();
  for (const part of seen) have.set(part.type, (have.get(part.type) ?? 0) + 1);
  const needed = NEEDED.map(part => ({ ...part, have: have.get(part.type) ?? 0 }));
  const short = needed.filter(part => part.have < part.need);
  const wanted = new Set(NEEDED.map(part => part.type));
  return {
    meta: `${seen.length} in view`,
    heading: short.length ? 'Needs attention' : null,
    alert: true,
    rows: short.map(part => [`${part.label} — ${part.have ? `needs ${part.need}, ${part.have} in view` : 'needed, none in view'}`, `${part.need} / ${part.have}`]),
    available: needed.map(part => `${part.label} ${part.need}/${part.have}`),
    extras: [...have].filter(([type]) => !wanted.has(type)).map(([type, count]) => `${type} ×${count}`),
  };
}
