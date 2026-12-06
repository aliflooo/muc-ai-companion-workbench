import { MOCK_MODE } from '../../state/mode.js';
import { Rich } from '../../lib/text.jsx';

export function Sidebar({ state, dispatch }) {
  return MOCK_MODE ? <MockSteps state={state} /> : <ProjectSteps state={state} dispatch={dispatch} />;
}

/** The mock demo's fixed Lab 3 list. */
function MockSteps({ state }) {
  const steps = ['Gather components', 'Connect power rails', 'Place the LED', 'Connect ground', 'Connect resistor', 'Test the LED'];
  const completed = steps.flatMap((_, i) => state.scene === 'done' || state.build.statuses[i + 1] === 'done' ? [i + 1] : []);
  const active = steps.findIndex((_, i) => !completed.includes(i + 1));
  return (
    <nav className="sidebar scroll" aria-label="Lab steps">
      <div className="mock-lab-title"><small>LAB 3</small><h2>LED circuit</h2></div>
      <Progress done={completed.length} of={steps.length} />
      <p className="simple-count">{completed.length} of {steps.length} steps complete</p>
      <h2 className="mock-step-heading">Lab steps</h2>
      <ol className="simple-steps">{steps.map((step, i) => <li key={i} className={i === active ? 'current' : completed.includes(i + 1) ? 'complete' : ''} aria-current={i === active ? 'step' : undefined}>
        <span className="step-number">{completed.includes(i + 1) ? '✓' : i + 1}</span><span>{step}</span>
      </li>)}</ol>
    </nav>
  );
}

function Progress({ done, of }) {
  return <div className="simple-progress" role="progressbar" aria-label="Lab progress" aria-valuemin={0} aria-valuemax={of || 1} aria-valuenow={done}><span style={{ width: `${of ? done / of * 100 : 0}%` }} /></div>;
}

/**
 * The steps of the session's project. There are none until a project is picked or planned
 * in the chat. While the plan is a draft they are only listed; once the build is started
 * they are fixed, and each is ticked off by hand.
 */
function ProjectSteps({ state, dispatch }) {
  const { project, scene, completed } = state;
  const steps = project?.steps ?? [];
  const building = scene === 'build';
  const active = building ? steps.findIndex((_, i) => !completed.includes(i + 1)) : -1;
  return (
    <nav className="sidebar scroll" aria-label="Lab steps">
      <h2 className="simple-heading">Lab steps</h2>
      {!project && <p className="simple-count">No project yet. Pick one in the chat, or describe what you want to build, and its steps will appear here.</p>}
      {project && <div className="project-title"><small>{building ? 'Project' : 'Draft plan'}</small><strong>{project.title}</strong></div>}
      {building && <><Progress done={completed.length} of={steps.length} /><p className="simple-count">{completed.length} of {steps.length} steps complete</p></>}
      <ol className="simple-steps">{steps.map((step, i) => <li key={i} className={i === active ? 'current' : completed.includes(i + 1) ? 'complete' : ''} aria-current={i === active ? 'step' : undefined}>
        {building
          ? <label><input type="checkbox" checked={completed.includes(i + 1)} disabled={Boolean(state.pending)} onChange={() => dispatch({ type: 'toggle-step', index: i + 1 })} /><span>{step.title}{i === active && step.detail && <small><Rich text={step.detail} /></small>}</span></label>
          : <><span className="step-number">{i + 1}</span><span>{step.title}</span></>}
      </li>)}</ol>
      {project && !building && <>
        <button type="button" className="btn btn-primary btn-sm start-build" disabled={Boolean(state.pending)} onClick={() => dispatch({ type: 'start-build' })}>Start building</button>
        <p className="simple-count">Ask in the chat to change the plan. The steps are fixed once you start.</p>
      </>}
      {building && <p className="simple-count">Self-reported completion.</p>}
    </nav>
  );
}
