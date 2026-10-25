/**
 * Position sizing and Dhan intraday (equity) charges.
 *
 * Charges are approximate, from Dhan's published rate card for intraday
 * equity — check https://dhan.co/pricing/ if they change:
 *   brokerage   ₹20 or 0.03% per executed order, whichever is lower
 *   STT         0.025% on the sell side
 *   exchange    0.00297% of turnover (NSE)
 *   SEBI fee    ₹10 per crore of turnover
 *   stamp duty  0.003% on the buy side
 *   GST         18% on brokerage + exchange + SEBI fees
 */

import { useEffect, useState } from 'react';

export function charges(buyValue, sellValue) {
    const brokerage = Math.min(20, buyValue * 0.0003) + Math.min(20, sellValue * 0.0003);
    const turnover = buyValue + sellValue;
    const stt = sellValue * 0.00025;
    const exchange = turnover * 0.0000297;
    const sebi = turnover * 0.000001;
    const stamp = buyValue * 0.00003;
    const gst = 0.18 * (brokerage + exchange + sebi);
    return brokerage + stt + exchange + sebi + stamp + gst;
}

/** Shares so that hitting the stop loses about `riskPct` of capital (long or short). */
export function quantity({ capital, riskPct, leverage }, entry, stop) {
    const perShare = Math.abs(entry - stop);
    if (!(perShare > 0) || !(entry > 0)) return 0;
    const byRisk = (capital * riskPct) / 100 / perShare;
    const byCash = (capital * leverage) / entry;
    return Math.max(0, Math.floor(Math.min(byRisk, byCash)));
}

/** Net rupee outcome of a trade entered at `entry` and closed at `exit`,
 *  after charges. A short sells first and buys back later. */
export function netPnl(qty, entry, exit, side = 'long') {
    if (!qty) return 0;
    const short = side === 'short';
    const buy = qty * (short ? exit : entry);
    const sell = qty * (short ? entry : exit);
    return sell - buy - charges(buy, sell);
}

/**
 * Size and outcomes for one pick.
 *   sizing 'split' – capital × leverage shared equally by all of the day's
 *                    picks (how the backtest was run)
 *   sizing 'risk'  – hitting the stop loses ~riskPct of capital
 * `expected` is the model's expected result at 3:15 PM after charges;
 * `atTarget` only exists for picks that carry a target.
 */
/** Stop-loss options (safest first), with what each did in the 2025–26 hold-out backtest. */
export const STOP_OPTIONS = [
    { k: 1, label: 'Safe — 1σ', note: 'worst pick −8%, profit ≈ +0.43%/day, 12% of picks stopped' },
    { k: 1.5, label: 'Balanced — 1.5σ', note: 'worst pick −10%, profit ≈ +0.48%/day, 7% of picks stopped' },
    { k: 3, label: 'Max profit — 3σ', note: 'worst pick −18%, profit ≈ +0.50%/day, 2% of picks stopped' },
];
export const stopInfo = k => STOP_OPTIONS.find(o => o.k === Number(k)) || STOP_OPTIONS[1];

/** Stop price for a pick at `k` × its daily volatility from the entry. */
export function stopFor(pick, k) {
    const sigma = (pick.sigma_pct ?? 0) / 100;
    if (!sigma) return pick.stop;
    const move = pick.entry * sigma * k;
    return Math.round((pick.side === 'short' ? pick.entry + move : pick.entry - move) * 20) / 20;
}

/** Has this pick already moved against us by `k`σ (using its worst price so far)? */
export function stopHit(pick, k) {
    if (pick.worst == null || !pick.sigma_pct) return false;
    const adverse = pick.side === 'short' ? (pick.worst - pick.entry) / pick.entry : (pick.entry - pick.worst) / pick.entry;
    return adverse >= (pick.sigma_pct / 100) * k;
}

export function planFor(pick, settings, nPicks = 1, included = true) {
    const stop = stopFor(pick, settings.stopK ?? 1.5);
    let qty = 0;
    if (included) {
        qty = settings.sizing === 'risk'
            ? quantity(settings, pick.entry, stop)
            : Math.floor((settings.capital * settings.leverage) / Math.max(1, nPicks) / pick.entry);
    }
    const move = (pick.exp_ret ?? 0) * (pick.side === 'short' ? -1 : 1);
    return {
        qty,
        cost: qty * pick.entry,
        expected: netPnl(qty, pick.entry, pick.entry * (1 + move), pick.side),
        atTarget: pick.target != null ? netPnl(qty, pick.entry, pick.target, pick.side) : null,
        stop,
        stopPct: Math.abs(stop - pick.entry) / pick.entry * 100,
        loss: netPnl(qty, pick.entry, stop, pick.side),
    };
}

const KEY = 'live_settings';
const DEFAULTS = { capital: 10000, riskPct: 1, leverage: 1, sizing: 'split', maxPicks: 5, stopK: 1.5 };

function load() {
    try {
        return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || '{}') };
    } catch {
        return DEFAULTS;
    }
}

const TIER_RANK = { confirmed: 0, model_only: 1, conflict: 2 };

/** Order picks: news-confirmed first, then model-only, then news conflicts;
 *  within a tier, biggest expected edge after costs first. */
export function rankPicks(picks) {
    return [...picks].sort((a, b) =>
        (TIER_RANK[a.tier] ?? 1) - (TIER_RANK[b.tier] ?? 1) || (b.exp_net_pct ?? 0) - (a.exp_net_pct ?? 0));
}

/** The `maxPicks` picks that get capital: confirmed first, never a news conflict. */
export function topPicks(picks, maxPicks) {
    return new Set(rankPicks(picks).filter(p => p.tier !== 'conflict').slice(0, maxPicks).map(p => p.symbol));
}

/** Capital / risk / leverage, remembered in this browser. */
export function useSettings() {
    const [s, setS] = useState(load);
    useEffect(() => {
        try { localStorage.setItem(KEY, JSON.stringify(s)); } catch { /* private mode */ }
    }, [s]);
    return [s, patch => setS(prev => ({ ...prev, ...patch }))];
}

export const inr = (v, d = 2) =>
    v == null || isNaN(v) ? '—' : `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d })}`;

export const signedInr = v =>
    v == null || isNaN(v) ? '—' : `${v >= 0 ? '+' : '−'}${inr(Math.abs(v))}`;

export const pct = (v, d = 2) =>
    v == null || isNaN(v) ? '—' : `${v >= 0 ? '+' : ''}${Number(v).toFixed(d)}%`;

export const timeOf = iso =>
    iso ? new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata' }) : '—';

/** Replay grading at the user's stop: did the day's high/low touch it? */
export function replayResult(pick, k) {
    const a = pick.actual;
    if (!a) return null;
    const stop = stopFor(pick, k);
    const short = pick.side === 'short';
    const hit = short ? a.high >= stop : a.low <= stop;
    const exit = hit ? stop : a.close;
    const net = ((exit - pick.entry) / pick.entry) * (short ? -1 : 1) * 100 - (pick.cost_pct ?? 0);
    return { hit, exit, net };
}
