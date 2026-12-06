const ROWS = 8;
const NONE = '—';

/**
 * Voltage, current and power for each breadboard row, as in the first prototype.
 *
 * Nothing measures the board yet, so every value is left blank. `readings` is there for
 * when something does: { total: [V, mA, mW], rows: { 1: [V, mA, mW, 'ok' | 'bad'], … } }.
 */
export function BoardReadings({ readings }) {
  const [volts, milliamps, milliwatts] = readings?.total ?? [NONE, NONE, NONE];
  return (
    <section className="section" aria-labelledby="rows-title">
      <div className="section-head"><h2 id="rows-title">Board readings</h2><span>Rows 1–{ROWS}</span></div>
      <div className="readings-summary">
        <span><strong>{volts}</strong> V</span><span><strong>{milliamps}</strong> mA</span><span><strong>{milliwatts}</strong> mW</span>
      </div>
      <table className="readings-table" aria-label={readings ? 'Breadboard readings' : 'Breadboard readings: none yet'}>
        <thead><tr><th scope="col">Row</th><th scope="col">V</th><th scope="col">mA</th><th scope="col">mW</th><th scope="col"><span className="sr-only">Status</span></th></tr></thead>
        <tbody>{Array.from({ length: ROWS }, (_, index) => {
          const row = index + 1;
          const [v, ma, mw, status] = readings?.rows?.[row] ?? [NONE, NONE, NONE, ''];
          return (
            <tr key={row}>
              <th scope="row">{row}</th><td>{v}</td><td>{ma}</td><td>{mw}</td>
              <td className={status === 'bad' ? 'bad' : ''} aria-label={status === 'bad' ? 'Check reading' : status === 'ok' ? 'Verified' : undefined}>{status === 'bad' ? '!' : status === 'ok' ? '✓' : ''}</td>
            </tr>
          );
        })}</tbody>
      </table>
    </section>
  );
}
