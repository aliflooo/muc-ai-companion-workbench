import { suggestions } from '../../state/live.js';

/**
 * The row above the text box: what the student most likely wants to do next, one click
 * each. A new session offers the basic circuits; a draft offers questions about the plan; a build offers
 * Done, Explain more and Debug for the open step. What is offered is worked out from the
 * session in src/state/live.js.
 */
export function Suggestions({ state, dispatch }) {
  const { label, options } = suggestions(state);
  return (
    <div className="suggestions" role="group" aria-label="Suggestions">
      <span>{label}</span>
      {options.map(option => (
        <button key={option.label} type="button" className={`chip${option.likely ? ' likely' : ''}`} title={option.hint} disabled={Boolean(state.pending)} onClick={() => dispatch(option.action)}>
          {option.label}
        </button>
      ))}
    </div>
  );
}
