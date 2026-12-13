import { Rich } from '../../lib/text.jsx';

/**
 * A project's plan in the chat: what it makes, its steps and its parts. Under it, what can
 * be done with it. A drafted plan can be started. A change of plan the student agreed to
 * in the chat is already in the step list, and can be taken back. One the assistant put
 * forward unasked waits for a yes or a no, and until then the step list stays as it is.
 */
export function PlanCard({ block, state, dispatch, busy }) {
  const { plan } = block;
  const current = state.project?.id === plan.id;
  const open = state.scene === 'build' && block.proposal && block.answer == null && state.proposal === block.key;
  return (
    <div className="plan-card" data-current-draft={current && state.scene === 'plan' ? true : undefined}>
      <div className="plan-head"><strong>{plan.title}</strong><span>{plan.steps.length} steps</span></div>
      {plan.goal && <p className="plan-goal">{plan.goal}</p>}
      <ol className="plan-steps">
        {plan.steps.map((step, i) => <li key={i}><b>{step.title}</b>{step.detail && <span><Rich text={step.detail} /></span>}</li>)}
      </ol>
      {plan.parts.length > 0 && <>
        <small>Parts</small>
        <ul className="plan-parts">
          {plan.parts.map((part, i) => <li key={i}><code>{part.need} ×</code><span>{part.name}{part.note && <i> · {part.note}</i>}</span></li>)}
        </ul>
      </>}
      {plan.source === 'assistant' && <p className="plan-caution">Written by the assistant, and not checked by anything else. Read it through before you wire, and wire only while the stand’s green LED is lit.</p>}
      <div className="plan-foot">
        {current && state.scene === 'plan' && <>
          <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={() => dispatch({ type: 'start-build' })}>Start building</button>
          <span>or tell me what to change</span>
        </>}
        {current && state.scene === 'build' && <span>This is the plan you are building.</span>}
        {current && state.scene === 'build' && state.undo?.key === block.key && <button type="button" className="btn btn-sm" disabled={busy} onClick={() => dispatch({ type: 'undo-plan' })}>Go back to the plan before</button>}
        {open && <>
          <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={() => dispatch({ type: 'answer-proposal', value: 'use' })}>Switch to this plan</button>
          <button type="button" className="btn btn-sm" disabled={busy} onClick={() => dispatch({ type: 'answer-proposal', value: 'keep' })}>Keep the current plan</button>
        </>}
        {!current && !open && <span>{{ kept: 'Not used. The step list was left as it was.', undone: 'Taken back. The step list follows the plan before this one.' }[block.answer] ?? 'Replaced by a later plan.'}</span>}
      </div>
    </div>
  );
}
