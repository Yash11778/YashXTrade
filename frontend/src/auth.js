/**
 * Auth client — talks to the MongoDB-backed /api/auth endpoints.
 *
 * The token is the source of truth for "am I signed in"; the cached user
 * object is only there so the shell can render a name without a round trip.
 */

import { API_BASE } from './config';

const API = `${API_BASE}/api/auth`;
const TOKEN_KEY = 'rth_token';
const USER_KEY = 'rth_user';

export function getToken() {
    return localStorage.getItem(TOKEN_KEY);
}

export function getUser() {
    try {
        const raw = localStorage.getItem(USER_KEY);
        return raw ? JSON.parse(raw) : null;
    } catch {
        return null;
    }
}

export function isAuthenticated() {
    return Boolean(getToken());
}

function persist(token, user) {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
}

/** Throw an Error carrying the server's `detail` message, if any. */
async function toError(res) {
    let detail = `Request failed (${res.status})`;
    try {
        const body = await res.json();
        if (typeof body.detail === 'string') {
            detail = body.detail;
        } else if (Array.isArray(body.detail) && body.detail[0]?.msg) {
            // FastAPI validation errors come back as a list
            detail = body.detail[0].msg;
        }
    } catch {
        /* non-JSON response — keep the generic message */
    }
    return new Error(detail);
}

export async function signup({ name, email, password }) {
    const res = await fetch(`${API}/signup`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, email, password }),
    });
    if (!res.ok) throw await toError(res);

    const data = await res.json();
    persist(data.token, data.user);
    return data.user;
}

export async function login({ email, password }) {
    const res = await fetch(`${API}/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
    });
    if (!res.ok) throw await toError(res);

    const data = await res.json();
    persist(data.token, data.user);
    return data.user;
}

/** Revoke the session server-side, then clear it locally regardless. */
export async function logout() {
    const token = getToken();
    if (token) {
        try {
            await fetch(`${API}/logout`, {
                method: 'POST',
                headers: { Authorization: `Bearer ${token}` },
            });
        } catch {
            /* offline or server down — still sign out locally */
        }
    }
    clearSession();
}

/**
 * Confirm the stored token is still valid server-side.
 * Returns the user, or null if the session is gone (and clears it).
 */
export async function fetchMe() {
    const token = getToken();
    if (!token) return null;

    let res;
    try {
        res = await fetch(`${API}/me`, {
            headers: { Authorization: `Bearer ${token}` },
        });
    } catch {
        // Network/server hiccup — keep the session rather than punting the
        // user to the login page over a blip.
        return getUser();
    }

    if (res.status === 401) {
        clearSession();
        return null;
    }
    if (!res.ok) return getUser();

    const data = await res.json();
    localStorage.setItem(USER_KEY, JSON.stringify(data.user));
    return data.user;
}
