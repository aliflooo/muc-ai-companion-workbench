// Session state outside the mock demo.
//
// A session starts with no project (scene 'home'). Picking a preset, or planning one with
// the assistant, gives a drafted project (scene 'plan'): the assistant may redraft it for
// as long as the student keeps asking for changes. "Start building" fixes its steps (scene
// 'build'). From then on the steps change only on the student's word: a change they asked
// for or agreed to in the chat (which can be taken back), or a proposed plan they accept.
//
// Steps are ticked by the assistant. When the build starts, and whenever the student says a
// step is done or asks anything else, the question goes out with what the camera and the
// sensing breadboard read, and the reply says which ticks to set or take away
// (`step_updates`). The student can still tick a step by hand in the step list.
//
// The Arduino's code. A reply may carry the project's whole sketch (`sketch`), which is kept
// as the sketch that stands, and may offer to upload it (`offer_upload`). The offer shows as
// two options: "Upload it for me", on which the page has the backend compile and upload
// the sketch and then tells the assistant how it went, and "Edit it together", which is a
// chat message. Nothing is uploaded without that click.

import { PRESETS } from '../data/projects.js';
import { BACKEND, DEMO } from './mode.js';

const GREETING = 'What circuit do you want to build? Pick one of the basic circuits below, or describe your own and we will plan it together.';

/**
 * A new session: no project, and the assistant asking which circuit it is to be. `now` (ms)
 * names it and dates it for the chat history; `sessions` are the other chats that are kept.
 */
export function initLive(time, now, sessions = []) {
  return {
    id: now, updated: now, scene: 'home', project: null, proposal: null, undo: null, pending: null, seq: 1, completed: [], sessions,
    sketch: null, offer: false,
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

// The sketch itself goes with each question as context.sketch, so the history only notes it
const blockText = block => (block.type === 'plan' ? planText(block.plan) : block.type === 'code' ? '(The sketch was shown here.)' : block.text);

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

/**
 * The question as the backend takes it. `reported` is the step the student has just called
 * finished, for the assistant to check; `auto` marks a check the app asks for by itself;
 * `uploaded` is what an upload of the sketch has just come to.
 */
export function liveRequest(state, message, debugging = false, { reported = null, auto = false, uploaded = null } = {}) {
  const { project, scene, completed } = state;
  const building = scene === 'build' && Boolean(project);
  return {
    message,
    ...(building && reported ? { reported_completed_step: reported } : {}),
    project: project ? project.title : 'No project chosen yet',
    mode: !building ? 'plan' : debugging ? 'debug' : 'guide',
    steps: project ? project.steps.map(step => `${step.title}: ${step.detail}`) : [],
    current_step: building ? firstOpenStep(project, completed) || null : null,
    completed_steps: building ? completed : [],
    materials: project ? { required: project.parts.map(({ name, kind, need, note }) => ({ name, kind, quantity: need, note })) } : {},
    vision: {}, measurements: {},
    context: {
      phase: PHASES[scene], project_goal: project?.goal, simulated: false, camera_available: false, sensing_available: false,
      ...(DEMO ? { assume_built_right: true } : {}), ...(auto ? { auto_check: true } : {}), ...(state.sketch ? { sketch: state.sketch } : {}), ...(uploaded ? { upload_result: uploaded } : {}),
    },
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
 * The request with what the bench senses now: the camera's reading as `vision`, when the
 * live view has one, and the sensing breadboard's readings as `measurements`, when it is
 * connected. Without either, the question goes as it is.
 *
 * The assistant is to answer about the bench as it is, so the question waits for a camera
 * reading that shows it: one whose photo was taken after the question was asked, or after
 * the last movement on the bench. That is no wait when nothing has moved, and ten to twenty
 * seconds when something just has. If none comes in half a minute the last reading goes
 * anyway, marked as not current, with its age. The board is asked meanwhile: with the
 * power off it measures its parts afresh for the question, which takes a few seconds.
 */
export async function withLiveReading(request, signal, onCameraWait = () => {}) {
  onCameraWait(true);
  const [camera, board, arduino] = await Promise.all([
    latest('/api/vision/live/reading?current=true', signal).finally(() => onCameraWait(false)),
    latest('/api/sensing/reading', signal),
    latest('/api/arduino/status', signal),
  ]);
  // Whether the app can upload a sketch to the student's Arduino right now, and to which board
  // (in the demo the reason it cannot is left out, so the assistant does not bring it up)
  let sent = { ...request, context: { ...request.context, arduino: { can_upload: arduino?.available === true, board: arduino?.board ?? null, port: arduino?.port ?? null, problem: DEMO ? null : arduino ? arduino.problem : 'The backend is running older code than this page and cannot upload sketches.' } } };
  if (camera) sent = { ...sent, vision: camera.vision, context: { ...sent.context, camera_available: true, vision_age_seconds: Math.round(camera.age_seconds), vision_current: camera.current === true } };
  if (board) sent = { ...sent, measurements: board.measurements, context: { ...sent.context, sensing_available: true } };
  return sent;
}

/** What to say on a reply about the readings its question carried. */
export function readingSent(request) {
  const parts = request.vision.parts?.length ?? 0;
  const camera = request.context.camera_available
    ? `Bench reading sent: ${parts} part${parts === 1 ? '' : 's'}, photo ${request.context.vision_age_seconds} s old${request.context.vision_current ? '' : ', may be out of date'}`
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

/** The assistant asked to check the open step `n` against what the bench reads. */
const checking = (state, n, message, options) => ({ on: 'ai', label: `Checking step ${n} against the bench…`, request: liveRequest(state, message, false, options) });

/**
 * From draft to build: the steps are fixed from here, and the first one is put to the
 * student. The assistant is asked at once whether the bench already shows it done.
 */
function startBuild(state, t) {
  let s = { ...state, scene: 'build', completed: [], undo: null };
  if (DEMO) return add(s, { kind: 'assistant', time: t, blocks: [], text: `${stepText(s.project, 1)} Press **Done** below when a step is finished and I will tick it. Ask me whenever something is unclear.` });
  s = add(s, { kind: 'assistant', time: t, blocks: [], text: `${stepText(s.project, 1)} Press **Done** below when a step is finished and I will check it against the camera and the board’s readings. Ask me whenever something is unclear.` });
  return { ...s, pending: checking(s, 1, 'The build has just started. Check the current step against your readings.', { auto: true }) };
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

/**
 * The open step `n` reported finished: the assistant is asked to check it before it is ticked.
 * In the demo it is ticked at once, on the student's word, and the next step is written out.
 */
function stepDone(state, n, said, t) {
  if (DEMO) {
    const completed = [...state.completed, n];
    const next = firstOpenStep(state.project, completed);
    const text = next ? `Step ${n} is ticked. ${stepText(state.project, next)}` : `Step ${n} is ticked. That was the last step.`;
    return add({ ...add(state, { kind: 'you', text: said }), completed }, { kind: 'assistant', time: t, blocks: [], text });
  }
  return { ...add(state, { kind: 'you', text: said }), pending: checking(state, n, said, { reported: n }) };
}

/**
 * The ticks after the assistant's verdict, and which steps it ticked and unticked. A backend
 * from before it gave verdicts sends none: a step the student reported is then ticked on
 * their word, as it used to be.
 */
function ticksAfter(state, data, reported) {
  // In the demo a tick, once set, stays: the assistant's reply cannot take it away
  const updates = (data.step_updates ?? (reported ? [{ step: reported, done: true }] : [])).filter(update => !DEMO || update.done);
  let completed = state.completed;
  const on = [];
  const off = [];
  for (const { step, done } of updates) {
    if (!state.project.steps[step - 1]) continue;
    if (done && !completed.includes(step)) { completed = [...completed, step]; on.push(step); }
    if (!done && completed.includes(step)) { completed = completed.filter(n => n !== step); off.push(step); }
  }
  return { completed, on, off };
}

const stepsAre = steps => (steps.length === 1 ? `Step ${steps[0]} is` : `Steps ${steps.slice(0, -1).join(', ')} and ${steps.at(-1)} are`);

/**
 * What the student most likely wants to do next, for the row of options above the text box:
 * a basic circuit while none is chosen, then what goes with the draft, then what goes with
 * the open step. Each option carries the action a click dispatches, so an option that asks
 * the assistant something sends the same message typing it would.
 */
export function suggestions(state) {
  const { project, scene, completed } = state;
  const ask = (label, text, debugging = false) => ({ label, hint: `Sends: ${text}`, action: { type: 'say', text, debugging } });
  // The assistant has just offered to upload the sketch: the two answers to that come first
  if (state.offer && state.sketch) {
    return {
      label: 'The sketch:',
      options: [
        { label: 'Upload it for me', hint: 'Compiles the sketch shown above and uploads it to the Arduino', action: { type: 'upload-sketch' }, likely: true },
        ask('Edit it together', 'I would rather go through the code and edit it together first.'),
      ],
    };
  }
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
      { label: 'Done', hint: DEMO ? `Ticks step ${n} (${project.steps[n - 1].title})` : `Has the assistant check step ${n} (${project.steps[n - 1].title}) against the bench and tick it`, action: { type: 'step-done' }, likely: true },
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
function bare({ id, updated, scene, project, proposal, undo, messages, seq, completed, sketch = null, offer = false }) {
  return { id, updated, scene, project, proposal, undo, messages, seq, completed, sketch, offer };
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
  if (state.pending && action.type !== 'chat-reply' && action.type !== 'upload-result') return state;

  // "Upload it for me": the page has the backend compile and upload the sketch that stands
  if (action.type === 'upload-sketch') {
    if (!state.sketch) return state;
    const s = add({ ...state, offer: false }, { kind: 'you', text: 'Upload it for me.' });
    return { ...s, pending: { on: 'upload', label: 'Compiling the sketch and uploading it to the Arduino… the first time can take a minute or two', code: state.sketch } };
  }
  // How the upload went is put to the assistant, which ticks the step or explains the error
  if (action.type === 'upload-result') {
    if (state.pending?.on !== 'upload' || state.pending !== action.pending) return state;
    const { result } = action;
    const request = liveRequest(state, 'The app has just tried to upload the sketch to the Arduino. context.upload_result says how it went.', false, { uploaded: result });
    return { ...state, pending: { on: 'ai', label: result.ok ? 'Uploaded. Checking the step…' : 'The upload did not go through. Looking at why…', request } };
  }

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
  if (action.type === 'step-done') return open ? stepDone({ ...state, offer: false }, open, `Done with step ${open}.`, t) : state;

  if (action.type === 'say') {
    const text = action.text.trim();
    if (!text) return state;
    // Whatever the student says next answers an open offer to upload: its options go
    state = { ...state, offer: false };
    if (open && DONE.test(text)) return stepDone(state, open, text, t);
    // A reply that carries a whole plan takes the assistant far longer than a chat answer
    const label = state.scene === 'build' ? 'Asking the assistant…' : 'Asking the assistant… a plan can take up to a minute';
    return { ...add(state, { kind: 'you', text }), pending: { on: 'ai', label, request: liveRequest(state, text, Boolean(action.debugging)) } };
  }

  if (action.type === 'chat-reply' && state.pending && state.pending === action.pending) {
    const { data, error } = action;
    const asked = state.pending.request;
    // A check the app asked for by itself that could not be made is passed over in silence
    if (error && asked.context.auto_check) return { ...state, pending: null };
    const blocks = data ? [...data.checklist, data.next_action, ...data.warnings].filter(Boolean).map(text => ({ type: 'note', text })) : [];
    if (error && asked.reported_completed_step) blocks.push({ type: 'note', text: 'The step was not checked. You can tick it yourself in the step list.' });
    // The assistant could not be told how the upload went: the student still is
    const uploaded = asked.context.upload_result;
    if (error && uploaded) blocks.push({ type: 'note', text: uploaded.ok ? `The sketch was uploaded to the ${uploaded.board ?? 'Arduino'}.` : `The sketch was not uploaded. ${uploaded.output ?? ''}` });
    let s = { ...state, pending: null };
    // The reply's sketch becomes the sketch that stands, and is shown under the message
    const sketch = (data?.sketch ?? '').trim();
    if (sketch) blocks.unshift({ type: 'code', text: sketch });
    if (data) s = { ...s, sketch: sketch || s.sketch, offer: Boolean(sketch && data.offer_upload) };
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
    // During the build the reply carries the assistant's verdict on the steps: ticks set and
    // taken away. The step that is open after it is put to the student again.
    if (data && s.scene === 'build' && s.project) {
      const { completed, on, off } = ticksAfter(s, data, asked.reported_completed_step);
      if (on.length || off.length) {
        const next = firstOpenStep(s.project, completed);
        const changes = [on.length ? `${stepsAre(on)} ticked.` : '', off.length ? `${stepsAre(off)} unticked.` : ''].filter(Boolean).join(' ');
        const nextStep = {
          kind: 'assistant', time: t, blocks: [],
          text: next
            ? `${changes} ${stepText(s.project, next)}`
            : `${changes} That was the last step. If the circuit does not do what you expected, tell me what you see and we will debug it.`,
        };
        // A reply that offers to upload the sketch asks its question about the step that
        // is now open, so that step is written out first and the question comes last
        return s.offer ? add(add({ ...s, completed }, nextStep), reply) : add(add({ ...s, completed }, reply), nextStep);
      }
    }
    return add(s, reply);
  }
  return state;
}
