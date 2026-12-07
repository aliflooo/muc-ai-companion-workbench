import { useCallback, useEffect, useState } from 'react';
import { BACKEND } from '../../state/mode.js';

const OLD_BACKEND = { connected: false, tone: 'bad', message: 'The backend is running older code than this page. Restart it to see the board readings.' };
const NO_BACKEND = { connected: false, tone: 'bad', message: `The backend on ${new URL(BACKEND).host} is not answering.` };

/**
 * The sensing breadboard: what it reads now, asked for once a second, and its two buttons.
 *
 * `board` is the backend's answer (GET /api/sensing/status), or null before the first one.
 * `power(on)` switches the rails and `scan()` measures the parts again; while one is out
 * `busy` names it, and `error` holds the board's refusal, such as a shorted rail.
 *
 * Asking is what keeps the backend reading the board, as with the camera.
 */
export function useSensing(enabled = true) {
  const [board, setBoard] = useState(null);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!enabled) return undefined;
    let stopped = false;
    let timer;
    async function ask() {
      let answer = NO_BACKEND;
      try {
        const response = await fetch(`${BACKEND}/api/sensing/status`);
        answer = response.ok ? await response.json() : OLD_BACKEND;
      } catch {
        // the backend is not running: say so, and keep asking
      }
      if (stopped) return;
      setBoard(answer);
      timer = setTimeout(ask, 1000);
    }
    ask();
    return () => { stopped = true; clearTimeout(timer); };
  }, [enabled]);

  const act = useCallback(async (what, body) => {
    setBusy(what);
    setError(null);
    try {
      const response = await fetch(`${BACKEND}/api/sensing/${what}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}),
      });
      const data = await response.json();
      if (response.ok) setBoard(data);
      else setError(typeof data.detail === 'string' ? data.detail : 'The board did not do that.');
    } catch {
      setError(NO_BACKEND.message);
    }
    setBusy(null);
  }, []);

  const power = useCallback(on => act('power', { on }), [act]);
  const scan = useCallback(() => act('scan'), [act]);
  return { board: enabled ? board : null, busy, error, power, scan };
}
