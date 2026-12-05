export function initLive() {
  return { scene: 'build', messages: [], pending: null, seq: 0, steps: [], completed: [] };
}

export function liveRequest(state, message) {
  return {
    message,
    project: 'Lab 3 · LED circuit',
    mode: state.steps.length ? 'guide' : 'plan',
    steps: state.steps,
    current_step: state.steps.findIndex((_, i) => !state.completed.includes(i + 1)) + 1 || null,
    completed_steps: state.completed,
    materials: {}, vision: {}, measurements: {},
    context: { phase: state.scene, simulated: false, camera_available: false },
    history: state.messages.filter(m => !m.error).slice(-12).map(m => ({ role: m.kind === 'you' ? 'user' : 'assistant', content: [m.text, ...(m.blocks ?? []).map(b => b.text)].join('\n').slice(0, 16000) })),
  };
}

/**
 * The request with the bench camera's latest reading as `vision`, when the live view has one.
 * The reading comes from a photo some seconds old, so its age goes along in the context.
 * Without a reading (camera off, or no board in sight) the question goes as it is.
 */
export async function withLiveReading(request, signal) {
  try {
    const response = await fetch('http://localhost:8000/api/vision/live/reading', { signal });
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

export function liveReducer(state, action) {
  if (action.type === 'reset') return initLive();
  if (action.type === 'go' || action.type === 'preset') return state;
  if (action.type === 'toggle-step' && !state.pending && state.steps[action.index - 1]) {
    return { ...state, completed: state.completed.includes(action.index) ? state.completed.filter(n => n !== action.index) : [...state.completed, action.index] };
  }
  if (action.type === 'say') {
    const text = action.text.trim();
    if (!text || state.pending) return state;
    return { ...state, seq: state.seq + 1, messages: [...state.messages, { kind: 'you', id: state.seq + 1, text }], pending: { on: 'ai', label: 'Asking the assistant…', request: liveRequest(state, text) } };
  }
  if (action.type === 'chat-reply' && state.pending && state.pending === action.pending) {
    const { data, error } = action;
    const notes = data ? [...data.checklist, data.next_action, ...data.warnings].filter(Boolean).map(text => ({ type: 'note', text })) : [];
    const steps = !state.steps.length && state.pending.request.mode === 'plan' && data?.checklist?.length ? data.checklist : state.steps;
    return { ...state, steps, pending: null, seq: state.seq + 1, messages: [...state.messages, { kind: 'assistant', id: state.seq + 1, time: action.time, text: error ?? data.message, error: Boolean(error), blocks: notes, seen: error ? undefined : action.seen }] };
  }
  return state;
}
