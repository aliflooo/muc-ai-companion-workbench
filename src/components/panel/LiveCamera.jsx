import { useEffect, useState } from 'react';
import { BACKEND } from '../../state/mode.js';

const DOTS = { good: 'var(--dot-green)', busy: 'var(--dot-yellow)', bad: 'var(--dot-red)' };
const VIEWS = [['camera', 'Camera'], ['close-up', 'Close-up']];

/**
 * The bench camera's video with the breadboard scanner's latest reading drawn over it.
 *
 * The backend makes the pictures (GET /api/vision/live): the browser only shows them.
 * `status` is useLiveStatus's answer, which the panel asks for once a second.
 */
export function LiveCamera({ status }) {
  const [view, setView] = useState('camera');
  const [large, setLarge] = useState(false);
  const [brokenAt, setBrokenAt] = useState(null); // the status tick at which the pictures stopped arriving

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
        {/* After the pictures break off they are asked for afresh at the next status, not at once */}
        {brokenAt !== status.tick && (
          <img
            key={`${status.session}-${brokenAt}`}
            src={`${BACKEND}/api/vision/live?view=${shown}&width=${large ? 1600 : 640}`}
            alt="Live overhead view of the bench, with the parts and pins the scanner read drawn on it"
            title={large ? 'Click to make smaller' : 'Click to enlarge'}
            onClick={() => setLarge(!large)}
            onError={() => setBrokenAt(status.tick)}
          />
        )}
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
