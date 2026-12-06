import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/inter';
import '@fontsource-variable/jetbrains-mono';
import './styles/tokens.css';
import './styles/app.css';
import App from './App.jsx';
import { applyTheme, savedTheme } from './lib/theme.js';

// Set the theme before the first paint so the page doesn't flash.
applyTheme(savedTheme());

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
