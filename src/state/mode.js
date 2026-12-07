// Vite exposes only VITE_-prefixed variables to browser code.
export const MOCK_MODE = import.meta.env.VITE_MOCK_MODE === 'true';
// Where the backend answers. VITE_BACKEND_URL points the page at another one, such as a second copy under test.
// The demo branch. A step is ticked when the student presses Done, without the assistant
// checking it against the bench, no tick is taken away again, and the page shows no faults:
// none from the assistant, the board readings or the parts list. Set to false for the app
// that checks.
export const DEMO = true;
export const BACKEND = import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000';
