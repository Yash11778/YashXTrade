// Base URL for the backend API.
// - Production (Vercel): set VITE_API_BASE_URL to your Render URL, e.g.
//   https://quant-3es2.onrender.com
// - Local dev: leave it unset; calls go to /api and Vite proxies to localhost:8000.
export const API_BASE = import.meta.env.VITE_API_BASE_URL || '';
