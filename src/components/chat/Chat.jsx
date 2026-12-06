import { MOCK_MODE } from '../../state/mode.js';
import { useEffect, useRef, useState } from 'react';
import { Rich } from '../../lib/text.jsx';
import { Icon } from '../ui/Icon.jsx';
import { Button, Resistor, Status, Tag } from '../ui/Primitives.jsx';
import { BANDS } from '../../data/lab.js';
import { Block, RunLog } from './Blocks.jsx';

function Message({ message, state, dispatch }) {
  const failed = MOCK_MODE && message.blocks?.find(b => b.type === 'check' && b.variant === 'fail');
  if (failed) {
    const answered = failed.answer != null;
    return (
      <div className="msg-assistant">
        <AssistantAvatar />
        <div className="msg-body">
          <div className="msg-meta"><b>Lab assistant</b><time>{message.time}</time></div>
          <div className="card">
            <div className="card-head"><span>Wrong resistor detected</span><Tag color="red" dot>Wrong value</Tag></div>
            <div className="card-body">
              <p className="card-text">The board has a 10kΩ resistor.</p>
              <div className="grid-2">
                <div className="resistor-cell bad"><Resistor bands={BANDS['10k']} scale={1.6} /><span><small>On board</small><b>10kΩ</b></span></div>
                <div className="resistor-cell"><Resistor bands={BANDS['220']} scale={1.6} /><span><small>Required</small><b>220Ω</b></span></div>
              </div>
              <p className="card-text">Swap in the 220Ω resistor, then check again.</p>
            </div>
            <div className="card-foot">
              <Button kind="primary" icon="check" disabled={answered || Boolean(state.pending)}
                onClick={() => dispatch({ type: 'answer', key: failed.key, value: 'swapped' })}>I've swapped it</Button>
            </div>
          </div>
        </div>
      </div>
    );
  }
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
          <AssistantAvatar />
          <div className="msg-body">
            <div className="msg-meta"><b>Lab assistant</b><time>{message.time}</time></div>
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
      <AssistantAvatar />
      <span className="typing"><i /><i /><i /></span>
      <span className="pending-label">{label}</span>
    </div>
  );
}

export function Chat({ state, dispatch }) {
  const [draft, setDraft] = useState('');
  const thread = useRef(null);
  const failureIndex = MOCK_MODE ? state.messages.findIndex(m => m.blocks?.some(b => b.type === 'check' && b.variant === 'fail')) : -1;
  const lastUser = failureIndex >= 0 ? state.messages.slice(0, failureIndex).findLastIndex(m => m.kind === 'you') : -1;
  const visibleMessages = lastUser >= 0 ? state.messages.slice(lastUser).filter(m => m.kind === 'you' || m.kind === 'assistant') : state.messages;
  const showOpening = lastUser >= 0;


  useEffect(() => {
    const el = thread.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
  }, [state.messages.length, state.pending]);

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
        <div className={`thread-inner${state.scene === 'home' ? ' centered' : ''}`}>
          {!MOCK_MODE && !state.messages.length && <p className="empty-chat">Ask the assistant to get started with Lab 3.</p>}
          {showOpening && <div className="msg-assistant"><AssistantAvatar /><div className="msg-body"><div className="msg-meta"><b>Lab assistant</b></div><p>Connect a 220Ω resistor from row 1 to row 3. Tell me when it's in.</p></div></div>}
          {visibleMessages.map(m => <Message key={m.id} message={m} state={state} dispatch={dispatch} />)}
          {state.pending && <Pending label={state.pending.label} />}
        </div>
      </div>
      <form className="composer" onSubmit={e => { e.preventDefault(); send(draft); }}>
        {MOCK_MODE && <div className="chips">{['Read resistor bands', 'Where is row 3?'].map(prompt => <button key={prompt} type="button" className="chip" disabled={Boolean(state.pending)} onClick={() => send(prompt)}>{prompt}</button>)}</div>}
        <div className="composer-box">
          <label className="grow"><span className="sr-only">Message the lab assistant</span>
            <input value={draft} onChange={e => setDraft(e.target.value)} placeholder="Ask about Lab 3…" />
          </label>
          <button type="submit" className="send" aria-label="Send" disabled={!draft.trim() || Boolean(state.pending)}><Icon name="arrow-up" size={16} stroke={2.2} /></button>
        </div>
      </form>
    </main>
  );
}
