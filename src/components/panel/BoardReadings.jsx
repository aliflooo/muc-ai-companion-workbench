import { DEMO } from '../../state/mode.js';

const ROWS = 8;
const NONE = '—';
const DOTS = { good: 'var(--dot-green)', live: 'var(--accent)', busy: 'var(--dot-yellow)', bad: 'var(--dot-red)' };

const shown = (value, digits) => (value === null || value === undefined ? NONE : value.toFixed(digits));
const ago = seconds => (seconds < 90 ? `${seconds} s ago` : `${Math.round(seconds / 60)} min ago`);

/**
 * What the sensing breadboard reads in rows 1 to 8, in the card of the first prototype.
 *
 * `sensing` is useSensing's answer. With the power on the card shows the rail's voltage,
 * current and power, and the voltage of each row's two halves. The board measures one
 * current, the rails', so there is none per row. With the power off the rails are cut and
 * those are dashes; the list below then says which parts and wires the board measured.
 *
 * Without `sensing` (the mock demo) every value is a dash and there are no buttons.
 *
 * In the demo (DEMO) the card leaves out what the board could not do: a refused button, a
 * shorted rail, rows it could not measure. What it did measure is shown as always.
 */
export function BoardReadings({ sensing }) {
  const board = sensing?.board;
  const on = board?.power === 'on';
  const parts = board?.parts;
  return (
    <section className="section readings" aria-labelledby="rows-title">
      <div className="section-head"><h2 id="rows-title">Board readings</h2><span>{board?.simulated ? 'Simulated · ' : ''}Rows 1–{ROWS}</span></div>
      {board && <p className="readings-state"><span className="tag-dot" style={{ background: DOTS[board.tone] }} />{board.message}</p>}
      {board?.connected && (
        <div className="readings-controls">
          <button type="button" className="btn btn-sm" disabled={Boolean(sensing.busy)} onClick={() => sensing.power(!on)}>
            {sensing.busy === 'power' ? 'Switching…' : on ? 'Power off' : 'Power on'}
          </button>
          <button type="button" className="btn btn-sm btn-ghost" disabled={on || Boolean(sensing.busy) || board.scanning}
            title={on ? 'Parts are measured with the power off' : 'Measure the parts in rows 1 to 8 again'} onClick={sensing.scan}>
            {sensing.busy === 'scan' || board.scanning ? 'Measuring…' : 'Measure parts'}
          </button>
        </div>
      )}
      {!DEMO && sensing?.error && <p className="readings-error" role="alert">{sensing.error}</p>}
      <div className="readings-summary">
        <span><strong>{shown(board?.rail_v, 2)}</strong> V</span><span><strong>{shown(board?.current_ma, 1)}</strong> mA</span><span><strong>{shown(board?.power_mw, 1)}</strong> mW</span>
      </div>
      <table className="readings-table" aria-label={board?.rows ? 'Voltage of each breadboard row' : 'Voltage of each breadboard row: none yet'}>
        <thead><tr><th scope="col">Row</th><th scope="col">a–e (V)</th><th scope="col">f–j (V)</th></tr></thead>
        <tbody>{Array.from({ length: ROWS }, (_, index) => {
          const row = index + 1;
          const [left, right] = board?.rows?.[row] ?? [null, null];
          return <tr key={row}><th scope="row">{row}</th><td>{shown(left, 2)}</td><td>{shown(right, 2)}</td></tr>;
        })}</tbody>
      </table>
      {parts && (
        <div className="readings-parts">
          <small>Measured with the power off · {ago(parts.age_seconds)}</small>
          {!DEMO && parts.rail_short && <p className="readings-error">The + and − rails are shorted together.</p>}
          {!DEMO && parts.cannot_measure && <p className="readings-error">{parts.cannot_measure}</p>}
          {parts.lines.length > 0
            ? <ul>{parts.lines.map(line => <li key={line}>{line}</li>)}</ul>
            : !DEMO && !parts.cannot_measure && <p className="empty-note">Nothing is plugged into rows 1 to {ROWS}.</p>}
          {!DEMO && parts.not_measured.length > 0 && <p className="empty-note">Not measured, driven from outside: {parts.not_measured.join(', ')}</p>}
        </div>
      )}
    </section>
  );
}
