// Vite exposes only VITE_-prefixed variables to browser code.
export const MOCK_MODE = import.meta.env.VITE_MOCK_MODE === 'true';
// Where the backend answers. VITE_BACKEND_URL points the page at another one, such as a second copy under test.
export const BACKEND = import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000';
