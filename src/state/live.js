// Session state outside the mock demo.
//
// A session starts with no project (scene 'home'). Picking a preset, or planning one with
// the assistant, gives a drafted project (scene 'plan'): the assistant may redraft it for
// as long as the student keeps asking for changes. "Start building" fixes its steps (scene
// 'build'). From then on the steps change only on the student's word: a change they asked
// for or agreed to in the chat (which can be taken back), or a proposed plan they accept.

import { PRESETS } from '../data/projects.js';
import { BACKEND } from './mode.js';

const GREETING = 'What circuit do you want to build? Pick one of the basic circuits below, or describe your own and we will plan it together.';

/**
 * A new session: no project, and the assistant asking which circuit it is to be. `now` (ms)
 * names it and dates it for the chat history; `sessions` are the other chats that are kept.
 */
export function initLive(time, now, sessions = []) {
  return {
    id: now, updated: now, scene: 'home', project: null, proposal: null, undo: null, pending: null, seq: 1, completed: [], sessions,
    messages: [{ id: 1, kind: 'assistant', time, text: GREETING, blocks: [] }],
  };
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

export function liveRequest(state, message, debugging = false) {
  const { project, scene, completed } = state;
  const building = scene === 'build' && Boolean(project);
  return {
    message,
    project: project ? project.title : 'No project chosen yet',
    mode: !building ? 'plan' : debugging ? 'debug' : 'guide',
    steps: project ? project.steps.map(step => `${step.title}: ${step.detail}`) : [],
    current_step: building ? firstOpenStep(project, completed) || null : null,
    completed_steps: building ? completed : [],
    materials: project ? { required: project.parts.map(({ name, kind, need, note }) => ({ name, kind, quantity: need, note })) } : {},
    vision: {}, measurements: {},
    context: { phase: PHASES[scene], project_goal: project?.goal, simulated: false, camera_available: false, sensing_available: false },
    history: history(state.messages),
  };
}

/** What the backend answers at `path`, or null when it has nothing there or is down. */
async function latest(path, signal) {
  try {
    const response = await fetch(`${BACKEND}${path}`, { signal });
    return response.ok ? await response.json() : null;
  } catch {
    return null; // if the backend is down, the question itself will say so
  }
}

/**
 * The request with what the bench senses now: the camera's latest reading as `vision`, when
 * the live view has one, and the sensing breadboard's readings as `measurements`, when it
 * is connected. The camera's reading comes from a photo some seconds old, so its age goes
 * along in the context. With the power off the board measures its parts afresh for the
 * question, which takes a few seconds. Without either, the question goes as it is.
 */
export async function withLiveReading(request, signal) {
  const [camera, board] = await Promise.all([latest('/api/vision/live/reading', signal), latest('/api/sensing/reading', signal)]);
  let sent = request;
  if (camera) sent = { ...sent, vision: camera.vision, context: { ...sent.context, camera_available: true, vision_age_seconds: Math.round(camera.age_seconds) } };
  if (board) sent = { ...sent, measurements: board.measurements, context: { ...sent.context, sensing_available: true } };
  return sent;
}

/** What to say on a reply about the readings its question carried. */
export function readingSent(request) {
  const parts = request.vision.parts?.length ?? 0;
  const camera = request.context.camera_available
    ? `Bench reading sent: ${parts} part${parts === 1 ? '' : 's'}, photo ${request.context.vision_age_seconds} s old`
    : 'No bench reading sent';
  return request.context.sensing_available ? `${camera} · board readings, power ${request.measurements.power}` : camera;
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
  return add(s, { kind: 'assistant', time: t, blocks: [], text: `${stepText(s.project, 1)} Press **Done** below when a step is finished, or tick it in the list, and ask me whenever something is unclear.` });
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

// ---------------------------------------------------------------- suggestions

/** A typed message that only reports the open step finished. It is ticked like the Done option. */
const DONE = /^(i'?m |i am |all )?(done|finished)[.!]*$/i;

/** The open step `n` ticked from the chat, and the next one put to the student. Nothing is asked of the assistant. */
function stepDone(state, n, said, t) {
  const completed = [...state.completed, n];
  const next = firstOpenStep(state.project, completed);
  const s = add({ ...state, completed }, { kind: 'you', text: said });
  return add(s, {
    kind: 'assistant', time: t, blocks: [],
    text: next
      ? `Step ${n} is ticked. ${stepText(state.project, next)}`
      : `Step ${n} is ticked, and that was the last one. If the circuit does not do what you expected, tell me what you see and we will debug it.`,
  });
}

/**
 * What the student most likely wants to do next, for the row of options above the text box:
 * a basic circuit while none is chosen, then what goes with the draft, then what goes with
 * the open step. Each option carries the action a click dispatches, so an option that asks
 * the assistant something sends the same message typing it would.
 */
export function suggestions(state) {
  const { project, scene, completed } = state;
  const ask = (label, text, debugging = false) => ({ label, hint: `Sends: ${text}`, action: { type: 'say', text, debugging } });
  if (!project) {
    return { label: 'Basic circuits:', options: PRESETS.map(preset => ({ label: preset.title, hint: preset.blurb, action: { type: 'pick-project', id: preset.id } })) };
  }
  if (scene !== 'build') {
    return {
      label: 'Draft plan:',
      options: [
        { label: 'Start building', hint: 'Fixes the steps and shows the first one', action: { type: 'start-build' }, likely: true },
        ask('What do the parts do?', 'What does each part in this plan do?'),
        ask('How does it work?', 'How does this circuit work?'),
      ],
    };
  }
  const n = firstOpenStep(project, completed);
  if (!n) {
    return {
      label: 'Every step is ticked:',
      options: [
        ask('What can I try next?', 'It works. What can I try next with this circuit?'),
        ask('How does it work?', 'How does this circuit work?'),
        ask('Debug', 'I finished every step and the circuit does not work. Help me debug it.', true),
      ],
    };
  }
  return {
    label: `Step ${n}:`,
    options: [
      { label: 'Done', hint: `Ticks step ${n} (${project.steps[n - 1].title}) and shows the next one`, action: { type: 'step-done' }, likely: true },
      ask('Explain more', `Explain step ${n} in more detail.`),
      ask('Debug', `Something is not working at step ${n}. Help me debug it.`, true),
    ],
  };
}

// ---------------------------------------------------------------- chat history

// Sessions are kept in this browser, so a chat can be opened again after New session or a
// reload. The open session carries the others in `sessions`; all of them are written to
// localStorage whenever anything changes.

const STORE = 'workbench.chats.v1';
const KEEP = 30;

/** A session as the history keeps it: without the other chats, and without a question in flight. */
function bare({ id, updated, scene, project, proposal, undo, messages, seq, completed }) {
  return { id, updated, scene, project, proposal, undo, messages, seq, completed };
}

/** Whether the student has picked or said anything yet. A session with only the greeting is not kept. */
const started = state => state.messages.some(m => m.kind === 'you');

/** Every chat that is kept, the open one included once it has begun, the last one touched first. */
export function chats(state) {
  const kept = state.sessions ?? [];
  const all = state.id && started(state) ? [bare(state), ...kept.filter(chat => chat.id !== state.id)] : kept;
  return [...all].sort((a, b) => b.updated - a.updated).slice(0, KEEP);
}

export function saveChats(state) {
  try {
    localStorage.setItem(STORE, JSON.stringify({ open: started(state) ? state.id : null, chats: chats(state) }));
  } catch { /* storage full or switched off: the session goes on, only unsaved */ }
}

/** The session a page load starts in: the chat that was open when the page was left, or a new one. */
export function restoreLive(time, now) {
  let open = null;
  let kept = [];
  try {
    const stored = JSON.parse(localStorage.getItem(STORE)) ?? {};
    open = stored.open;
    kept = (stored.chats ?? []).filter(chat => chat?.id && Array.isArray(chat.messages) && Array.isArray(chat.completed));
  } catch { /* nothing kept, or not readable: start empty */ }
  const chat = kept.find(c => c.id === open);
  return chat ? { ...chat, pending: null, sessions: kept.filter(c => c !== chat) } : initLive(time, now, kept);
}

// ---------------------------------------------------------------- reducer

/** The session after an action, dated by what was last said, planned or ticked in it. */
export function liveReducer(state, action) {
  const next = step(state, action);
  return next === state || action.type === 'open-chat' || action.type === 'delete-chat' ? next : { ...next, updated: action.now ?? next.updated };
}

function step(state, action) {
  const t = action.time;
  // New session: the one that was open stays in the chat history
  if (action.type === 'reset') return initLive(t, action.now, chats(state));
  if (action.type === 'open-chat') {
    const all = chats(state);
    const chat = all.find(c => c.id === action.id);
    if (!chat || chat.id === state.id) return state;
    return { ...chat, pending: null, sessions: all.filter(c => c !== chat) };
  }
  if (action.type === 'delete-chat') {
    const sessions = (state.sessions ?? []).filter(chat => chat.id !== action.id);
    return action.id === state.id ? initLive(t, action.now, sessions) : { ...state, sessions };
  }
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

  // The open step reported finished, by the Done option or by typing just that
  const open = state.scene === 'build' && state.project ? firstOpenStep(state.project, state.completed) : 0;
  if (action.type === 'step-done') return open ? stepDone(state, open, `Done with step ${open}.`, t) : state;

  if (action.type === 'say') {
    const text = action.text.trim();
    if (!text) return state;
    if (open && DONE.test(text)) return stepDone(state, open, text, t);
    // A reply that carries a whole plan takes the assistant far longer than a chat answer
    const label = state.scene === 'build' ? 'Asking the assistant…' : 'Asking the assistant… a plan can take up to a minute';
    return { ...add(state, { kind: 'you', text }), pending: { on: 'ai', label, request: liveRequest(state, text, Boolean(action.debugging)) } };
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
