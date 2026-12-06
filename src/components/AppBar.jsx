import { MOCK_MODE } from '../state/mode.js';

export function AppBar({ state, dispatch }) {
  const label = MOCK_MODE ? 'Lab 3 · LED circuit' : state.project?.title ?? 'No project selected';
  return (
    <header className="appbar">
      <span className="brand-name">AI Workbench</span>
      <span className="lab-label">{label}</span>
      <div className="appbar-right">
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => dispatch({ type: 'reset' })}>{MOCK_MODE ? 'Reset demo' : 'New session'}</button>
      </div>
    </header>
  );
}
