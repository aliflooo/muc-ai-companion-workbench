import { BACKEND, MOCK_MODE } from './state/mode.js';
import { liveReducer, readingSent, restoreLive, saveChats, withLiveReading } from './state/live.js';
import { useCallback, useEffect, useReducer, useState } from 'react';
import { reducer, initFromPreset } from './state/session.js';
import { LAB3, LAB4, sketch, serialLog } from './data/lab.js';
import { clock } from './lib/clock.js';
import { AppBar } from './components/AppBar.jsx';
import { Sidebar } from './components/sidebar/Sidebar.jsx';
import { Chat } from './components/chat/Chat.jsx';
import { ContextPanel } from './components/panel/ContextPanel.jsx';

/** How long a simulated check takes before its result appears. */
const CHECK_DELAY_MS = 1100;

function initialScene() {
  return 'check';
}

/** The last numbered question in the thread that is still waiting for an answer. */
function openOptions(state) {
  for (let i = state.messages.length - 1; i >= 0; i--) {
    const block = state.messages[i].blocks?.find(b => b.type === 'options' && b.answer == null);
    if (block) return block;
  }
  return null;
}

function chatRequest(state, message) {
  const debugging = state.scene === 'debug';
  const lab = debugging ? LAB4 : LAB3;
  const building = state.scene === 'build' || state.scene === 'test';
  const steps = (lab.steps ?? lab.tests).map(step => step.text);
  const turns = state.messages.filter(m => m.kind === 'you' || m.kind === 'assistant').slice(-12);
  const firstUser = turns.findIndex(m => m.kind === 'you');
  const pin = state.debug.fixedBy === 'code' ? 11 : 12;
  return {
    message, project: `${lab.label} · ${lab.title}`,
    mode: debugging ? 'debug' : ['home', 'plan'].includes(state.scene) ? 'plan' : 'guide',
    steps, current_step: building ? state.build.step : null,
    completed_steps: steps.flatMap((_, i) => (
      state.scene === 'done' || (building && state.build.statuses[i + 1] === 'done') ? [i + 1] : []
    )),
    materials: { simulated: true, required: lab.parts ?? [], extras: lab.extras ?? [] },
    context: {
      phase: state.scene, simulated: true,
      opening_prompt: firstUser < 0 ? turns.at(-1)?.text : undefined,
      ...(debugging ? { sketch: sketch(pin).join('\n'), serial: serialLog(pin) } : {}),
    },
    history: firstUser < 0 ? [] : turns.slice(firstUser).map(m => ({
      role: m.kind === 'you' ? 'user' : 'assistant',
      content: [m.text, ...(m.blocks ?? []).filter(b => b.type === 'note').map(b => b.text)].join('\n').slice(0, 16000),
    })),
  };
}

function chatReducer(state, action) {
  if (!MOCK_MODE) return liveReducer(state, action);
  if (action.type === 'go' || action.type === 'preset') return state;
  if (action.type === 'reset') return initFromPreset('check', action.time);
  if (action.type === 'say') {
    const text = action.text.trim();
    if (!text || state.pending) return state;
    const user = { kind: 'you', id: state.seq + 1, text };
    return {
      ...state, seq: user.id, messages: [...state.messages, user],
      pending: { on: 'ai', label: 'Asking the assistant…', request: chatRequest(state, text) },
    };
  }
  if (action.type === 'chat-reply') {
    if (state.pending?.on !== 'ai' || state.pending !== action.pending) return state;
    const { data, error } = action;
    const notes = data ? [...data.checklist, data.next_action, ...data.warnings].map(text => ({ type: 'note', text })) : [];
    const reply = { kind: 'assistant', id: state.seq + 1, time: action.time, text: error ?? data.message, blocks: notes };
    return { ...state, seq: reply.id, pending: null, messages: [...state.messages, reply] };
  }
  if (action.type === 'resolve' && (state.pending !== action.pending || state.pending?.on === 'ai')) return state;
  return reducer(state, action);
}

export default function App() {
  const [state, rawDispatch] = useReducer(chatReducer, null, () => MOCK_MODE ? initFromPreset(initialScene(), clock()) : restoreLive(clock(), Date.now()));
  const [view, setView] = useState('Chat');
  const dispatch = useCallback(action => {
    if (action.type === 'reset' || action.type === 'open-chat') setView('Chat');
    rawDispatch({ ...action, time: clock(), now: Date.now() });
  }, []);
  const [awaitingCamera, setAwaitingCamera] = useState(false);

  // Outside the mock demo every session is kept in this browser, for the chat history
  useEffect(() => {
    if (!MOCK_MODE) saveChats(state);
  }, [state]);

  useEffect(() => {
    const pending = state.pending;
    if (!pending) return undefined;
    // "Upload it for me": the backend compiles the sketch and uploads it to the Arduino
    if (pending.on === 'upload') {
      const controller = new AbortController();
      (async () => {
        let result;
        try {
          const response = await fetch(`${BACKEND}/api/arduino/upload`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ code: pending.code }), signal: controller.signal,
          });
          result = response.ok
            ? await response.json()
            : { ok: false, stage: 'find', output: response.status === 404 ? 'The backend is running older code than this page and cannot upload. Restart it.' : `The backend answered with error ${response.status}.` };
        } catch {
          if (controller.signal.aborted) return;
          result = { ok: false, stage: 'find', output: `Could not reach the backend on ${new URL(BACKEND).host}.` };
        }
        dispatch({ type: 'upload-result', pending, result });
      })();
      return () => controller.abort();
    }
    if (pending.on === 'ai') {
      const controller = new AbortController();
      // A question waits for a camera reading that shows the bench as it is now. When that
      // takes more than a moment, the chat says what it is waiting for.
      let slow;
      const cameraWait = waiting => {
        clearTimeout(slow);
        if (waiting) slow = setTimeout(() => setAwaitingCamera(true), 1500);
        else setAwaitingCamera(false);
      };
      async function getReply() {
        try {
          // Outside the mock demo each question carries what the bench camera and the board read
          const request = MOCK_MODE ? pending.request : await withLiveReading(pending.request, controller.signal, cameraWait);
          const response = await fetch(`${BACKEND}/api/assist`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(request), signal: controller.signal,
          });
          const data = await response.json();
          if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Assistant request failed.');
          dispatch({ type: 'chat-reply', pending, data, seen: MOCK_MODE ? undefined : readingSent(request) });
        } catch (err) {
          if (!controller.signal.aborted) {
            const detail = err instanceof TypeError ? `Could not reach the backend on ${new URL(BACKEND).host}.` : err.message;
            dispatch({ type: 'chat-reply', pending, error: `Assistant error: ${detail}` });
          }
        }
      }
      getReply();
      return () => {
        controller.abort();
        cameraWait(false);
      };
    }
    const id = setTimeout(() => dispatch({ type: 'resolve', pending }), CHECK_DELAY_MS);
    return () => clearTimeout(id);
  }, [state.pending, dispatch]);

  // Number keys answer the open question, as the 1 / 2 / 3 hints promise.
  useEffect(() => {
    const onKey = e => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const typing = e.target.closest?.('input, textarea, [contenteditable="true"]');
      if (typing && e.target.value) return;
      const block = openOptions(state);
      const option = block?.options[Number(e.key) - 1];
      if (!option || state.pending) return;
      e.preventDefault();
      dispatch({ type: 'answer', key: block.key, value: option.id });
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [state, dispatch]);

  return (
    <div className={`app${MOCK_MODE ? ' mock-mode' : ''}`}>
      <AppBar state={state} dispatch={dispatch} />
      {!MOCK_MODE && <nav className="mobile-views" aria-label="Workbench views">
        {['Chat', 'Steps', 'Bench'].map(name => (
          <button type="button" key={name} aria-pressed={view === name} onClick={() => setView(name)}>{name}</button>
        ))}
      </nav>}
      <div className="cols" data-view={MOCK_MODE ? undefined : view}>
        <Sidebar state={state} dispatch={dispatch} />
        <Chat state={state} dispatch={dispatch} view={view} awaitingCamera={awaitingCamera} />
        <ContextPanel state={state} dispatch={dispatch} />
      </div>
    </div>
  );
}
