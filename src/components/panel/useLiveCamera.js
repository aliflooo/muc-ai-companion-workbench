import { useEffect, useState } from 'react';
import { BACKEND } from '../../state/mode.js';

const STARTING = { video: false, reading: false, session: null, tone: 'busy', message: 'Starting the camera', tick: 0 };
const NO_BACKEND = { video: false, reading: false, session: null, tone: 'bad', message: `The backend on ${new URL(BACKEND).host} is not answering.` };

/**
 * The live view's status, asked for once a second: whether the bench camera has video,
 * whether it has a reading, and one line on what it shows. `tick` counts the answers.
 *
 * Asking is what keeps the backend's camera running, so the camera and the scanner stop
 * a few seconds after the last page that asks goes away.
 */
export function useLiveStatus(enabled = true) {
  const [status, setStatus] = useState(STARTING);

  useEffect(() => {
    if (!enabled) return undefined;
    let stopped = false;
    let timer;
    let tick = 0;
    async function ask() {
      let answer = NO_BACKEND;
      try {
        const response = await fetch(`${BACKEND}/api/vision/live/status`);
        if (response.ok) answer = await response.json();
      } catch {
        // the backend is not running: say so, and keep asking
      }
      if (stopped) return;
      tick += 1;
      setStatus({ ...answer, tick });
      timer = setTimeout(ask, 1000);
    }
    ask();
    return () => { stopped = true; clearTimeout(timer); };
  }, [enabled]);

  return status;
}

const READING_EVERY_MS = 3000; // a new reading comes every ten seconds or so

/**
 * The reading the live view is drawing (the scanner's JSON), or null while there is none.
 * `active` is the status's `reading`: while it holds, the reading is fetched every few seconds.
 */
export function useLiveReading(active) {
  const [vision, setVision] = useState(null);

  useEffect(() => {
    if (!active) return undefined;
    let stopped = false;
    let timer;
    async function ask() {
      try {
        const response = await fetch(`${BACKEND}/api/vision/live/reading`);
        const data = response.ok ? await response.json() : null;
        if (!stopped) setVision(data ? data.vision : null);
      } catch {
        // the backend went away: the status says so, and the last reading stays until it does
      }
      if (!stopped) timer = setTimeout(ask, READING_EVERY_MS);
    }
    ask();
    return () => { stopped = true; clearTimeout(timer); };
  }, [active]);

  return active ? vision : null;
}
