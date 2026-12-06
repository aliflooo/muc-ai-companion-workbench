// Session state outside the mock demo.
//
// A session starts with no project (scene 'home'). Picking a preset, or planning one with
// the assistant, gives a drafted project (scene 'plan'): the assistant may redraft it for
// as long as the student keeps asking for changes. "Start building" fixes its steps (scene
// 'build'). From then on the steps change only on the student's word: a change they asked
// for or agreed to in the chat (which can be taken back), or a proposed plan they accept.

import { PRESETS } from '../data/projects.js';
import { BACKEND } from './mode.js';

export function initLive() {
  return { scene: 'home', project: null, proposal: null, undo: null, messages: [], pending: null, seq: 0, completed: [] };
}

/** The number of the first step not ticked yet, or 0 when all are. */
const firstOpenStep = (project, completed) => project.steps.findIndex((_, i) => !completed.includes(i + 1)) + 1;

/** A plan as the assistant reads it: in the request, and in the history of what was said. */
function planText(plan) {
  return [
    `Plan: ${plan.title}. ${plan.goal}`,
    ...plan.steps.map((step, i) => `${i + 1}. ${step.title}: ${step.detail}`),
    `Parts: ${plan.parts.map(part => `${part.need} x ${part.name}`).join('; ')}`,
  ].join('\n');
}

const blockText = block => (block.type === 'plan' ? planText(block.plan) : block.text);

/** The last turns as the API takes them: beginning with the student, same speaker's turns joined. */
function history(messages) {
  const turns = [];
  for (const m of messages.filter(m => !m.error && (m.kind === 'you' || m.kind === 'assistant')).slice(-12)) {
    const role = m.kind === 'you' ? 'user' : 'assistant';
    const content = [m.text, ...(m.blocks ?? []).map(blockText)].filter(Boolean).join('\n');
    if (!turns.length && role === 'assistant') continue;
    if (turns.at(-1)?.role === role) turns.at(-1).content += `\n\n${content}`;
    else turns.push({ role, content });
  }
  return turns.map(turn => ({ ...turn, content: turn.content.slice(0, 16000) }));
}

const PHASES = { home: 'choosing', plan: 'planning', build: 'building' };

export function liveRequest(state, message) {
  const { project, scene, completed } = state;
  const building = scene === 'build' && Boolean(project);
  return {
    message,
    project: project ? project.title : 'No project chosen yet',
    mode: building ? 'guide' : 'plan',
    steps: project ? project.steps.map(step => `${step.title}: ${step.detail}`) : [],
    current_step: building ? firstOpenStep(project, completed) || null : null,
    completed_steps: building ? completed : [],
    materials: project ? { required: project.parts.map(({ name, kind, need, note }) => ({ name, kind, quantity: need, note })) } : {},
    vision: {}, measurements: {},
    context: { phase: PHASES[scene], project_goal: project?.goal, simulated: false, camera_available: false },
    history: history(state.messages),
  };
}

/**
 * The request with the bench camera's latest reading as `vision`, when the live view has one.
 * The reading comes from a photo some seconds old, so its age goes along in the context.
 * Without a reading (camera off, or no board in sight) the question goes as it is.
 */
export async function withLiveReading(request, signal) {
  try {
    const response = await fetch(`${BACKEND}/api/vision/live/reading`, { signal });
    if (!response.ok) return request;
    const { vision, age_seconds: age } = await response.json();
    return { ...request, vision, context: { ...request.context, camera_available: true, vision_age_seconds: Math.round(age) } };
  } catch {
    return request; // if the backend is down, the question itself will say so
  }
}

/** What to say on a reply about the reading its question carried. */
export function readingSent(request) {
  if (!request.context.camera_available) return 'No bench reading sent';
  const parts = request.vision.parts?.length ?? 0;
  return `Bench reading sent: ${parts} part${parts === 1 ? '' : 's'}, photo ${request.context.vision_age_seconds} s old`;
}

// ---------------------------------------------------------------- projects

/** A project from a plan: a preset's, or one the assistant returned. `id` tells versions apart. */
function projectFrom(plan, id, source) {
  const steps = (plan.steps ?? []).map(step => ({ title: String(step.title ?? '').trim(), detail: String(step.detail ?? '').trim() })).filter(step => step.title);
  if (!String(plan.title ?? '').trim() || !steps.length) return null;
  return {
    id, source, title: plan.title.trim(), goal: String(plan.goal ?? '').trim(), steps,
    parts: (plan.parts ?? []).map(part => ({
      name: String(part.name ?? '').trim(), kind: part.kind ?? 'other',
      need: Math.max(1, Math.round(Number(part.need ?? part.quantity) || 1)), note: String(part.note ?? '').trim(),
    })).filter(part => part.name),
  };
}

const sameStep = (a, b) => Boolean(a && b) && a.title === b.title && a.detail === b.detail;
const sameProject = (a, b) => a.title === b.title && a.goal === b.goal && a.steps.length === b.steps.length && a.steps.every((step, i) => sameStep(step, b.steps[i]))
  && JSON.stringify(a.parts) === JSON.stringify(b.parts);

function add(state, message) {
  const id = state.seq + 1;
  return { ...state, seq: id, messages: [...state.messages, { id, ...message }] };
}

const planBlock = (project, proposal = false) => ({ type: 'plan', key: `plan-${project.id}`, plan: project, proposal, answer: null });
const stepText = (project, n) => `Step ${n}: **${project.steps[n - 1].title}**. ${project.steps[n - 1].detail}`;

/** The messages with the plan card `key` marked as answered. */
const answered = (messages, key, answer) => messages.map(m => (m.blocks?.some(b => b.key === key) ? { ...m, blocks: m.blocks.map(b => (b.key === key ? { ...b, answer } : b)) } : m));

function answerProposal(state, answer) {
  return { ...state, proposal: null, messages: answered(state.messages, state.proposal, answer) };
}

/** From draft to build: the steps are fixed from here, and the first one is put to the student. */
function startBuild(state, t) {
  const s = { ...state, scene: 'build', completed: [], undo: null };
  return add(s, { kind: 'assistant', time: t, blocks: [], text: `${stepText(s.project, 1)} Tick each step in the list as you finish it, and ask me whenever something is unclear.` });
}

/**
 * The build moved to a changed plan. Steps still called what they were, from the first one
 * on, keep their ticks. What the build was following is kept, so the change can be taken back.
 */
function switchPlan(state, project, t) {
  const changed = project.steps.findIndex((step, i) => step.title !== state.project.steps[i]?.title);
  const kept = state.completed.filter(n => n <= (changed < 0 ? project.steps.length : changed));
  const s = { ...state, project, completed: kept, undo: { project: state.project, completed: state.completed, key: `plan-${project.id}` } };
  const next = firstOpenStep(project, kept);
  return add(s, {
    kind: 'assistant', time: t, blocks: [],
    text: `The step list now follows the new plan${kept.length ? `, and ${kept.length} finished step${kept.length === 1 ? ' is' : 's are'} still ticked` : ''}. ${next ? stepText(project, next) : 'Every step is ticked.'}`,
  });
}

// ---------------------------------------------------------------- reducer

export function liveReducer(state, action) {
  const t = action.time;
  if (action.type === 'reset') return initLive();
  if (action.type === 'go' || action.type === 'preset') return state;
  if (state.pending && action.type !== 'chat-reply') return state;

  if (action.type === 'pick-project') {
    const preset = PRESETS.find(p => p.id === action.id);
    if (!preset || state.project) return state;
    const project = projectFrom(preset, state.seq + 2, 'preset');
    let s = add(state, { kind: 'you', text: preset.title });
    s = add(s, {
      kind: 'assistant', time: t, blocks: [planBlock(project)],
      text: `Here is the plan for **${project.title}**. Look through the steps and check that you have the parts. Do you want anything changed, or are you ready to start building? Tell me, or press **Start building**.`,
    });
    return { ...s, scene: 'plan', project, completed: [] };
  }

  if (action.type === 'start-build') {
    if (state.scene !== 'plan' || !state.project) return state;
    return startBuild(state, t);
  }

  // A changed plan the assistant put forward unasked during the build: taken only on a yes
  if (action.type === 'answer-proposal') {
    const block = state.messages.flatMap(m => m.blocks ?? []).find(b => b.key === state.proposal);
    if (state.scene !== 'build' || !block) return state;
    if (action.value !== 'use') return answerProposal(state, 'kept');
    return switchPlan(answerProposal(state, 'used'), block.plan, t);
  }

  // The last change of plan taken back: the steps and ticks as they were before it
  if (action.type === 'undo-plan') {
    if (state.scene !== 'build' || !state.undo) return state;
    const { project, completed, key } = state.undo;
    const s = { ...state, project, completed, undo: null, messages: answered(state.messages, key, 'undone') };
    const next = firstOpenStep(project, completed);
    return add(s, { kind: 'assistant', time: t, blocks: [], text: `The step list is back to the plan before that change. ${next ? stepText(project, next) : 'Every step is ticked.'}` });
  }

  if (action.type === 'toggle-step') {
    if (state.scene !== 'build' || !state.project?.steps[action.index - 1]) return state;
    return { ...state, completed: state.completed.includes(action.index) ? state.completed.filter(n => n !== action.index) : [...state.completed, action.index] };
  }

  if (action.type === 'say') {
    const text = action.text.trim();
    if (!text) return state;
    // A reply that carries a whole plan takes the assistant far longer than a chat answer
    const label = state.scene === 'build' ? 'Asking the assistant…' : 'Asking the assistant… a plan can take up to a minute';
    return { ...add(state, { kind: 'you', text }), pending: { on: 'ai', label, request: liveRequest(state, text) } };
  }

  if (action.type === 'chat-reply' && state.pending && state.pending === action.pending) {
    const { data, error } = action;
    const blocks = data ? [...data.checklist, data.next_action, ...data.warnings].filter(Boolean).map(text => ({ type: 'note', text })) : [];
    let s = { ...state, pending: null };
    const reply = { kind: 'assistant', time: t, text: error ?? data.message, error: Boolean(error), blocks, seen: error ? undefined : action.seen };
    // A backend from before plans existed sends no project_action at all, and cannot change a plan
    if (data && data.project_action === undefined) blocks.push({ type: 'note', text: 'The backend is running older code than this page and cannot change the project. Restart it to plan in the chat.' });
    // The reply may carry a whole plan: a first one, or a changed one. One that says what the
    // project already says changes nothing.
    const planned = data?.plan ? projectFrom(data.plan, state.seq + 1, 'assistant') : null;
    if (planned && !(state.project && sameProject(planned, state.project))) {
      if (state.scene !== 'build') {
        blocks.unshift(planBlock(planned));
        return add({ ...s, scene: 'plan', project: planned, completed: [] }, reply);
      }
      s = answerProposal(s, 'kept'); // an older proposal still open is passed over
      if (data.project_action === 'set_plan') {
        // The student asked for this change, or agreed to it: the step list follows at once
        blocks.unshift(planBlock(planned));
        return switchPlan(add(s, reply), planned, t);
      }
      blocks.unshift(planBlock(planned, true));
      return add({ ...s, proposal: `plan-${planned.id}` }, reply);
    }
    // The student said in the chat that they are ready to build the drafted plan
    if (data?.project_action === 'start_build' && state.scene === 'plan' && state.project) return startBuild(add(s, reply), t);
    return add(s, reply);
  }
  return state;
}
