import { MOCK_MODE } from '../../state/mode.js';
import { Node } from '../ui/Primitives.jsx';

const MOCK_STEPS = ['Gather components', 'Connect power rails', 'Place the LED', 'Connect ground', 'Connect resistor', 'Test the LED'];

export function Sidebar({ state, dispatch }) {
  const steps = MOCK_MODE ? MOCK_STEPS : state.steps;
  const completed = MOCK_MODE
    ? steps.flatMap((_, i) => (state.scene === 'done' || state.build.statuses[i + 1] === 'done' ? [i + 1] : []))
    : state.completed;
  const active = steps.findIndex((_, i) => !completed.includes(i + 1));

  return (
    <nav className="sidebar scroll" aria-label="Lab steps">
      <div className="side-hero">
        <span className="side-eyebrow">Lab 3</span>
        <span className="side-title">LED circuit</span>
        {steps.length > 0 && (
          <div className="segments" role="progressbar" aria-label="Lab progress" aria-valuemin={0} aria-valuemax={steps.length} aria-valuenow={completed.length}>
            {steps.map((_, i) => <span key={i} className={completed.includes(i + 1) ? 'done' : i === active ? 'current' : ''} />)}
          </div>
        )}
        <span className="side-count">{steps.length ? `${completed.length} of ${steps.length} steps complete` : 'Steps will appear here.'}</span>
      </div>

      {steps.length > 0 && <h2 className="side-label">Lab steps</h2>}
      <ol className="timeline-list">
        {steps.map((step, i) => {
          const n = i + 1;
          const done = completed.includes(n);
          const current = i === active;
          const lineDone = done && (completed.includes(n + 1) || n === active);
          const content = current
            ? <div className="tl-card"><b>{step}</b></div>
            : <div className={`tl-row${done ? ' is-done' : ''}`}><span className="tl-text">{step}</span></div>;
          return (
            <li key={n} aria-current={current ? 'step' : undefined}>
              {i < steps.length - 1 && <span className={`tl-line${lineDone ? ' done' : ''}`} aria-hidden="true" />}
              <Node kind={done ? 'done' : current ? 'progress' : 'todo'} n={n} />
              {MOCK_MODE
                ? content
                : <button type="button" role="checkbox" aria-checked={done} className="tl-button" disabled={Boolean(state.pending)}
                  onClick={() => dispatch({ type: 'toggle-step', index: n })}>{content}</button>}
            </li>
          );
        })}
      </ol>
      {!MOCK_MODE && steps.length > 0 && <p className="side-note">Self-reported completion.</p>}
    </nav>
  );
}
