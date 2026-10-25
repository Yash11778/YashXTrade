import { useState, useEffect } from 'react';
import { Routes, Route, Navigate } from 'react-router-dom';
import { isAuthenticated, fetchMe } from './auth';
import LoginPage from './pages/LoginPage';
import SignupPage from './pages/SignupPage';
import AppShell from './pages/AppShell';
import IntradayPage from './pages/IntradayPage';
import IndexDeskPage from './pages/IndexDeskPage';
import ScorecardPage from './pages/ScorecardPage';
import './index.css';

function RequireAuth({ children }) {
  const [status, setStatus] = useState(isAuthenticated() ? 'checking' : 'out');

  // A stored token isn't proof of a live session — it may have been revoked
  // by signing out elsewhere or expired. Confirm it with the server once.
  useEffect(() => {
    if (status !== 'checking') return;
    let cancelled = false;
    fetchMe()
      .then(user => { if (!cancelled) setStatus(user ? 'in' : 'out'); })
      .catch(() => { if (!cancelled) setStatus('out'); });
    return () => { cancelled = true; };
  }, [status]);

  if (status === 'checking') {
    return (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100vh', gap: 10, color: 'var(--text-muted)' }}>
        <span className="spinner" /> Loading your workspace…
      </div>
    );
  }
  return status === 'in' ? children : <Navigate to="/login" replace />;
}

export default function App() {
  return (
    <Routes>
      {/* Public routes — "/" goes straight to the app (which asks for a login) */}
      <Route path="/" element={<Navigate to="/app" replace />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/signup" element={<SignupPage />} />

      {/* Protected app routes */}
      <Route
        path="/app"
        element={
          <RequireAuth>
            <AppShell />
          </RequireAuth>
        }
      >
        <Route index element={<IntradayPage />} />
        <Route path="index-desk" element={<IndexDeskPage />} />
        <Route path="scorecard" element={<ScorecardPage />} />
      </Route>

      {/* Fallback */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
