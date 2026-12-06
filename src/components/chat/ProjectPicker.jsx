import { PRESETS } from '../../data/projects.js';

const partsLine = project => project.parts.filter(part => !['arduino', 'breadboard'].includes(part.kind)).map(part => part.name).join(', ');

/**
 * What a new session shows over the empty chat: the ready-made projects, each a card to
 * click. Picking one fills the step list and the parts list from src/data/projects.js.
 */
export function ProjectPicker({ dispatch, disabled }) {
  return (
    <div className="project-picker">
      <h2>What do you want to build?</h2>
      <p>Pick a project to get its steps and parts list, or describe your own in the box below and plan it with the assistant.</p>
      <div className="project-cards">
        {PRESETS.map(project => (
          <button key={project.id} type="button" className="project-card" disabled={disabled} onClick={() => dispatch({ type: 'pick-project', id: project.id })}>
            <b>{project.title}</b>
            <span>{project.blurb}</span>
            <small>{project.steps.length} steps · {partsLine(project)}</small>
          </button>
        ))}
      </div>
    </div>
  );
}

/** The same projects as a row of small buttons, for while a project is still being talked over. */
export function ProjectChips({ dispatch, disabled }) {
  return (
    <div className="project-chips">
      <span>Or start from:</span>
      {PRESETS.map(project => <button key={project.id} type="button" className="chip" disabled={disabled} onClick={() => dispatch({ type: 'pick-project', id: project.id })}>{project.title}</button>)}
    </div>
  );
}
