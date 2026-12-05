import { useEffect, useRef, useState } from 'react';

const BACKEND = 'http://localhost:8000';
const DOTS = { good: 'var(--dot-green)', busy: 'var(--dot-yellow)', bad: 'var(--dot-red)' };
const STARTING = { video: false, reading: false, session: null, tone: 'busy', message: 'Starting the camera' };
const NO_BACKEND = { video: false, reading: false, session: null, tone: 'bad', message: 'The backend on localhost:8000 is not answering.' };
const VIEWS = [['camera', 'Camera'], ['close-up', 'Close-up']];

/**
 * The bench camera's video with the breadboard scanner's latest reading drawn over it.
 *
 * The backend makes the pictures (GET /api/vision/live): the browser only shows them.
 * Asking for the status once a second is what keeps the backend's camera running, so
 * the camera and the scanner stop a few seconds after this panel goes away.
 */
export function LiveCamera() {
  const [status, setStatus] = useState(STARTING);
  const [view, setView] = useState('camera');
  const [large, setLarge] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const broken = useRef(false); // the pictures stopped arriving: ask for them afresh at the next status

  useEffect(() => {
    let stopped = false;
    let timer;
    async function ask() {
      let answer = NO_BACKEND;
      try {
        const response = await fetch(`${BACKEND}/api/vision/live/status`);
        if (response.ok) answer = await response.json();
      } catch {
        // the backend is not running: say so, and keep asking
      }
      if (stopped) return;
      setStatus(answer);
      if (broken.current) {
        broken.current = false;
        setAttempt(n => n + 1);
      }
      timer = setTimeout(ask, 1000);
    }
    ask();
    return () => { stopped = true; clearTimeout(timer); };
  }, []);

  useEffect(() => {
    if (!large) return undefined;
    const close = event => { if (event.key === 'Escape') setLarge(false); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [large]);

  if (!status.video) {
    return (
      <div className="camera-offline">
        {status.tone === 'bad' ? 'Camera not connected' : 'Connecting to the camera'}
        <p>{status.message}</p>
      </div>
    );
  }

  const shown = status.reading ? view : 'camera'; // the close-up is cut out around the board, so it needs a reading
  return (
    <div className={`live-camera${large ? ' live-camera-large' : ''}`}>
      <figure className="camera camera-live">
        <img
          key={`${status.session}-${attempt}`}
          src={`${BACKEND}/api/vision/live?view=${shown}&width=${large ? 1600 : 640}`}
          alt="Live overhead view of the bench, with the parts and pins the scanner read drawn on it"
          title={large ? 'Click to make smaller' : 'Click to enlarge'}
          onClick={() => setLarge(!large)}
          onError={() => { broken.current = true; }}
        />
        <span className="cam-live"><span />Live</span>
      </figure>
      <div className="camera-controls">
        <div className="segmented" role="tablist" aria-label="View">
          {VIEWS.map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={shown === id}
              disabled={id === 'close-up' && !status.reading} onClick={() => setView(id)}>{label}</button>
          ))}
        </div>
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => setLarge(!large)}>{large ? 'Close' : 'Enlarge'}</button>
      </div>
      <p className="camera-status"><span className="tag-dot" style={{ background: DOTS[status.tone] }} />{status.message}</p>
    </div>
  );
}
