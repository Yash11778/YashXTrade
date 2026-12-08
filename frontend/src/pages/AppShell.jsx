import { useState, useEffect } from 'react';
import { NavLink, useNavigate, Outlet, Link } from 'react-router-dom';
import StockTicker from '../components/StockTicker';
import { LiveProvider } from '../live/LiveFeed';
import { getUser, logout as signOut } from '../auth';

const linkClass = ({ isActive }) => `topnav-link${isActive ? ' active' : ''}`;

export default function AppShell() {
    const navigate = useNavigate();
    const [user, setUser] = useState(null);

    useEffect(() => {
        const stored = getUser();
        if (!stored) { navigate('/login'); return; }
        setUser(stored);
    }, [navigate]);

    async function logout() {
        // Revokes the session server-side so the token can't be reused.
        await signOut();
        navigate('/login');
    }

    if (!user) return null;

    const initials = user.name
        ? user.name.split(' ').map(n => n[0]).join('').slice(0, 2).toUpperCase()
        : 'U';

    return (
        <LiveProvider>
            <div>
                {/* ── Top Navbar ─────────────────────────────────────── */}
                <nav className="topnav" aria-label="Main">
                    <Link to="/app" style={{ textDecoration: 'none', color: 'inherit' }}>
                        <div className="topnav-logo">
                            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12" /></svg>
                            YashXTrade
                        </div>
                    </Link>

                    <div className="topnav-links">
                        <NavLink to="/app" end className={linkClass}>
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" /></svg>
                            Quant Picks
                        </NavLink>
                        <NavLink to="/app/index-desk" className={linkClass}>
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 3v18h18" /><path d="M7 14l3-3 3 3 5-6" /></svg>
                            Index Desk
                        </NavLink>
                        <NavLink to="/app/scorecard" className={linkClass}>
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M9 11l3 3L22 4" /><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" /></svg>
                            Scorecard
                        </NavLink>
                    </div>

                    <div className="topnav-right">
                        <div className="user-badge">
                            <div className="user-avatar">{initials}</div>
                            {user.name}
                        </div>
                        <button className="btn btn-ghost btn-sm" onClick={logout}>Sign out</button>
                    </div>
                </nav>

                {/* ── Stock Ticker ────────────────────────────────────── */}
                <StockTicker />

                <div className="app-layout">
                    <main className="app-main">
                        <Outlet />
                    </main>
                </div>
            </div>
        </LiveProvider>
    );
}
