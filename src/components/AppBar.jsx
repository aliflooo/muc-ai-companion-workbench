import { useState } from 'react';
import { MOCK_MODE } from '../state/mode.js';
import { applyTheme, savedTheme } from '../lib/theme.js';
import { Icon } from './ui/Icon.jsx';
import { Mark } from './ui/Primitives.jsx';

function ThemeToggle() {
  const [theme, setTheme] = useState(savedTheme);
  const next = theme === 'dark' ? 'light' : 'dark';
  const toggle = () => { applyTheme(next); setTheme(next); };
  return (
    <button type="button" className="theme-toggle" onClick={toggle} aria-label={`Switch to ${next} mode`} title={`Switch to ${next} mode`}>
      <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={16} />
    </button>
  );
}

export function AppBar({ dispatch }) {
  return (
    <header className="appbar">
      <span className="brand"><Mark size={24} /><span className="brand-name">AI Workbench</span></span>
      <span className="lab-label"><Icon name="led" size={16} color="var(--text-2)" /><b>Lab 3</b><span className="muted">LED circuit</span></span>
      <div className="appbar-right">
        <ThemeToggle />
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => dispatch({ type: 'reset' })}>
          <Icon name="rotate" size={14} stroke={1.9} />{MOCK_MODE ? 'Reset demo' : 'New session'}
        </button>
      </div>
    </header>
  );
}
