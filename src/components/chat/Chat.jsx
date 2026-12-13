import { MOCK_MODE } from '../../state/mode.js';
import { useLayoutEffect, useRef, useState } from 'react';
import { Rich } from '../../lib/text.jsx';
import { Icon } from '../ui/Icon.jsx';
import { Status } from '../ui/Primitives.jsx';
import { BANDS } from '../../data/lab.js';
import { Resistor } from '../ui/Primitives.jsx';
import { Block, RunLog } from './Blocks.jsx';
import { Suggestions } from './Suggestions.jsx';

function Message({ message, state, dispatch }) {
  const failed = MOCK_MODE && message.blocks?.find(b => b.type === 'check' && b.variant === 'fail');
  if (failed) return <div className="msg-assistant"><div className="msg-body mock-check"><strong>Wrong resistor detected</strong><p>The board has a 10kΩ resistor.</p><div className="mock-resistors"><div><Resistor bands={BANDS['10k']} /><span>10kΩ · On board</span></div><div><Resistor bands={BANDS['220']} /><span>220Ω · Required</span></div></div><p>Swap in the 220Ω resistor, then check again.</p><button type="button" className="btn btn-sm" disabled={failed.answer != null || Boolean(state.pending)} onClick={() => dispatch({type:'answer', key:failed.key, value:'swapped'})}>I've swapped it</button></div></div>;
  switch (message.kind) {
    case 'you':
      return <div className="msg-you">{message.text}</div>;
    case 'divider':
      return <div className="divider"><span /><span className="divider-text"><Status kind={message.tone} size={13} />{message.text}</span><span /></div>;
    case 'activity':
      return <div className="activity"><Icon name={message.icon} size={15} color={message.tone === 'ok' ? 'var(--dot-green)' : undefined} /><span>{message.text}</span><time>{message.time}</time></div>;
    case 'runlog':
      return <RunLog message={message} dispatch={dispatch} />;
    case 'assistant':
      return (
        <div className="msg-assistant">
          <div className="msg-body">
            <div className="msg-meta"><b>Lab assistant</b><time>{message.time}</time>{message.seen && <span className="msg-seen">{message.seen}</span>}</div>
            <p><Rich text={message.text} /></p>
            {message.blocks?.map((b, i) => <Block key={b.key || i} block={b} state={state} dispatch={dispatch} />)}
          </div>
        </div>
      );
    default:
      return null;
  }
}

export function AssistantAvatar({ size = 28 }) {
  return (
    <span className="avatar" style={{ width: size, height: size }} aria-hidden="true">
      <svg width={size * 0.6} height={size * 0.6} viewBox="0 0 24 24"><g fill="#fff"><circle cx="6" cy="8" r="2.3" /><circle cx="12" cy="8" r="2.3" /><circle cx="18" cy="8" r="2.3" fill="#FFD3A8" /><circle cx="6" cy="16" r="2.3" /><circle cx="12" cy="16" r="2.3" /><circle cx="18" cy="16" r="2.3" /></g></svg>
    </span>
  );
}

function Pending({ label }) {
  return (
    <div className="msg-assistant pending" role="status">
      <span className="pending-label">{label}</span>
    </div>
  );
}

export function Chat({ state, dispatch, view, awaitingCamera = false }) {
  const [draft, setDraft] = useState('');
  const thread = useRef(null);
  const failureIndex = MOCK_MODE ? state.messages.findIndex(m => m.blocks?.some(b => b.type === 'check' && b.variant === 'fail')) : -1;
  const lastUser = failureIndex >= 0 ? state.messages.slice(0, failureIndex).findLastIndex(m => m.kind === 'you') : -1;
  const visibleMessages = lastUser >= 0 ? state.messages.slice(lastUser).filter(m => m.kind === 'you' || m.kind === 'assistant') : state.messages;
  const showOpening = lastUser >= 0;
  const placeholder = MOCK_MODE ? 'Ask about Lab 3…' : state.project ? `Ask about ${state.project.title}…` : 'Describe what you want to build…';

  const latest = state.messages.at(-1);
  const lastScroll = useRef(null);
  useLayoutEffect(() => {
    const el = thread.current;
    if (!el.clientHeight) return;
    const previous = lastScroll.current;
    if (previous?.latest === latest && previous.pending === state.pending) return;
    lastScroll.current = { latest, pending: state.pending };
    const draft = latest?.blocks?.some(block => block.type === 'plan') && el.querySelector('[data-current-draft]');
    el.scrollTop = draft
      ? el.scrollTop + draft.getBoundingClientRect().top - el.getBoundingClientRect().top - 12
      : el.scrollHeight;
  }, [latest, state.pending, view]);

  const send = text => {
    if (!text.trim()) return;
    dispatch({ type: 'say', text });
    setDraft('');
  };

  return (
    <main className="chat">
      <div className="chat-head">
        <h1>Lab assistant</h1>
      </div>
      <div ref={thread} className="thread scroll" role="log" aria-label="Conversation" aria-live="polite">
        <div className={`thread-inner${MOCK_MODE && state.scene === 'home' ? ' centered' : ''}`}>
          {showOpening && <div className="msg-assistant"><div className="msg-body"><p>Connect a 220Ω resistor from row 1 to row 3. Tell me when it's in.</p></div></div>}
          {visibleMessages.map(m => <Message key={m.id} message={m} state={state} dispatch={dispatch} />)}
          {state.pending && <Pending label={awaitingCamera ? 'Waiting for the camera’s next reading of the bench…' : state.pending.label} />}
        </div>
      </div>
      {MOCK_MODE && <div className="mock-prompts">{['Read resistor bands', 'Where is row 3?'].map(prompt => <button key={prompt} type="button" className="chip" disabled={Boolean(state.pending)} onClick={() => send(prompt)}>{prompt}</button>)}</div>}
      {/* Outside the mock demo, what the student most likely wants next: a circuit to start from, then options for the open step */}
      {!MOCK_MODE && <Suggestions state={state} dispatch={dispatch} />}
      <form className="composer" onSubmit={e => { e.preventDefault(); send(draft); }}>
        <div className="composer-box">
          <label className="grow"><span className="sr-only">Message the lab assistant</span>
            <input value={draft} onChange={e => setDraft(e.target.value)} placeholder={placeholder} />
          </label>
          <button type="submit" className="send" aria-label="Send" disabled={!draft.trim() || Boolean(state.pending)}>Send</button>
        </div>
      </form>
    </main>
  );
}
