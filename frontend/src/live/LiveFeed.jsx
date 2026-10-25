/**
 * LiveFeed — one shared connection to /api/live/stream for the whole app.
 *
 * The backend pushes the full live picture as Server-Sent Events whenever it
 * changes. EventSource can't send an Authorization header, so this reads the
 * stream with fetch() instead, and reconnects with backoff if it drops.
 */

import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { API_BASE } from '../config';
import { getToken } from '../auth';

const LiveContext = createContext(null);
const STALL_MS = 45000; // server pings every 15s; silence this long = dead link

export function LiveProvider({ children }) {
    const [state, setState] = useState(null);
    const [conn, setConn] = useState('connecting');
    const [error, setError] = useState('');
    const [receivedAt, setReceivedAt] = useState(0);
    const lastByte = useRef(Date.now());

    useEffect(() => {
        let stopped = false;
        let ctrl = null;
        let delay = 1000;

        const watchdog = setInterval(() => {
            if (ctrl && Date.now() - lastByte.current > STALL_MS) ctrl.abort();
        }, 5000);

        async function run() {
            while (!stopped) {
                ctrl = new AbortController();
                try {
                    const res = await fetch(`${API_BASE}/api/live/stream`, {
                        headers: { Authorization: `Bearer ${getToken()}` },
                        signal: ctrl.signal,
                    });
                    if (res.status === 401) {
                        setConn('error');
                        setError('Your session expired — sign in again.');
                        return;
                    }
                    if (!res.ok || !res.body) throw new Error(`Live feed HTTP ${res.status}`);
                    setConn('live');
                    setError('');
                    delay = 1000;
                    lastByte.current = Date.now();

                    const reader = res.body.getReader();
                    const decoder = new TextDecoder();
                    let buf = '';
                    while (!stopped) {
                        const { value, done } = await reader.read();
                        if (done) break;
                        lastByte.current = Date.now();
                        buf += decoder.decode(value, { stream: true });
                        let cut;
                        while ((cut = buf.indexOf('\n\n')) >= 0) {
                            const chunk = buf.slice(0, cut);
                            buf = buf.slice(cut + 2);
                            const data = chunk.split('\n')
                                .filter(l => l.startsWith('data: '))
                                .map(l => l.slice(6))
                                .join('\n');
                            if (!data) continue;
                            try {
                                setState(JSON.parse(data));
                                setReceivedAt(Date.now());
                            } catch { /* partial or malformed frame — skip */ }
                        }
                    }
                } catch (e) {
                    if (stopped) return;
                    if (e.name !== 'AbortError') setError(e.message);
                }
                if (stopped) return;
                setConn('reconnecting');
                await new Promise(r => setTimeout(r, delay));
                delay = Math.min(delay * 2, 15000);
            }
        }

        run();
        return () => {
            stopped = true;
            clearInterval(watchdog);
            ctrl?.abort();
        };
    }, []);

    return (
        <LiveContext.Provider value={{ state, conn, error, receivedAt }}>
            {children}
        </LiveContext.Provider>
    );
}

export function useLive() {
    return useContext(LiveContext) || { state: null, conn: 'off', error: '', receivedAt: 0 };
}

/** Re-render every `ms` so countdowns and "x s old" labels stay current. */
export function useNow(ms = 1000) {
    const [now, setNow] = useState(Date.now());
    useEffect(() => {
        const id = setInterval(() => setNow(Date.now()), ms);
        return () => clearInterval(id);
    }, [ms]);
    return now;
}

/** Seconds since the exchange snapshot behind the current state was taken. */
export function dataAge(state, receivedAt, now) {
    const base = state?.data?.snapshot_age_s;
    if (base == null) return null;
    return Math.round(base + (now - receivedAt) / 1000);
}
