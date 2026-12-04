import { MOCK_MODE } from '../../state/mode.js';

export function Sidebar({ state, dispatch }) {
  const steps = MOCK_MODE ? ['Gather components', 'Connect power rails', 'Place the LED', 'Connect ground', 'Connect resistor', 'Test the LED'] : state.steps;
  const completed = MOCK_MODE ? steps.flatMap((_, i) => state.scene === 'done' || state.build.statuses[i + 1] === 'done' ? [i + 1] : []) : state.completed;
  const active = steps.findIndex((_, i) => !completed.includes(i + 1));
  return (
    <nav className="sidebar scroll" aria-label="Lab steps">
      {MOCK_MODE && <div className="mock-lab-title"><small>LAB 3</small><h2>LED circuit</h2></div>}
      {!MOCK_MODE && <h2 className="simple-heading">Lab steps</h2>}
      <div className="simple-progress" role="progressbar" aria-label="Lab progress" aria-valuemin={0} aria-valuemax={steps.length || 1} aria-valuenow={completed.length}><span style={{width: `${steps.length ? completed.length / steps.length * 100 : 0}%`}} /></div>
      <p className="simple-count">{completed.length} of {steps.length} steps complete</p>
      {!steps.length && <p className="simple-count">Steps will appear here.</p>}
      {MOCK_MODE && <h2 className="mock-step-heading">Lab steps</h2>}
      <ol className="simple-steps">{steps.map((step, i) => <li key={i} className={i === active ? 'current' : completed.includes(i + 1) ? 'complete' : ''} aria-current={i === active ? 'step' : undefined}>
        {MOCK_MODE ? <><span className="step-number">{completed.includes(i + 1) ? '✓' : i + 1}</span><span>{step}</span></> : <label><input type="checkbox" checked={completed.includes(i + 1)} disabled={Boolean(state.pending)} onChange={() => dispatch({type: 'toggle-step', index: i + 1})}/><span>{step}</span></label>}
      </li>)}</ol>
      {!MOCK_MODE && steps.length > 0 && <p className="simple-count">Self-reported completion.</p>}
    </nav>
  );
}
