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
 * Stop-loss options (safest first). The stop sits at 1.5 × the stock's daily
 * volatility *or* the cap, whichever is closer. Numbers are the 2025–26
 * hold-out backtest with the top 5 picks/day and at most 1/5 of capital per
 * stock (quant/risk_v2.py).
 */
export const STOP_OPTIONS = [
    { id: 'safe', k: 1.5, cap: 0.02, label: 'Safe — max 2% loss per stock',
      note: 'profit ≈ +0.52%/day, worst day −2.8% of capital' },
    { id: 'balanced', k: 1.5, cap: 0.03, label: 'Balanced — max 3% loss per stock',
      note: 'profit ≈ +0.60%/day, worst day −2.8% of capital' },
    { id: 'wide', k: 1.5, cap: null, label: 'Wide — 1.5σ, no cap',
      note: 'profit ≈ +0.66%/day, worst day −4.6% (−9.7% in 2018–24)' },
];
export const stopInfo = id => STOP_OPTIONS.find(o => o.id === id) || STOP_OPTIONS[1];

function stopDistance(pick, id) {
    const o = stopInfo(id);
    const sigma = (pick.sigma_pct ?? 0) / 100;
    const d = sigma ? o.k * sigma : (o.cap ?? 0.03);
    return o.cap != null ? Math.min(d, o.cap) : d;
}

/** Stop price for a pick under the chosen stop-loss option. */
export function stopFor(pick, id) {
    const move = pick.entry * stopDistance(pick, id);
    return Math.round((pick.side === 'short' ? pick.entry + move : pick.entry - move) * 20) / 20;
}

/** Has this pick already moved against us past its stop (using its worst price so far)? */
export function stopHit(pick, id) {
    if (pick.worst == null) return false;
    const adverse = pick.side === 'short' ? (pick.worst - pick.entry) / pick.entry : (pick.entry - pick.worst) / pick.entry;
    return adverse >= stopDistance(pick, id);
}

/** Rupees per position in split mode: always 1/maxPicks of capital, so a
 *  thin day leaves cash idle instead of piling into one or two stocks. */
export const slotSize = settings => (settings.capital * settings.leverage) / Math.max(1, settings.maxPicks);

/**
 * Size and outcomes for one pick.
 *   sizing 'split' – capital × leverage shared equally by all of the day's
 *                    picks (how the backtest was run)
 *   sizing 'risk'  – hitting the stop loses ~riskPct of capital
 * `expected` is the model's expected result at 3:15 PM after charges;
 * `atTarget` only exists for picks that carry a target.
 */
export function planFor(pick, settings, included = true) {
    const stop = stopFor(pick, settings.stopMode);
    let qty = 0;
    if (included) {
        qty = settings.sizing === 'risk'
            ? quantity(settings, pick.entry, stop)
            : Math.floor(slotSize(settings) / pick.entry);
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
const DEFAULTS = { capital: 10000, riskPct: 1, leverage: 1, sizing: 'split', maxPicks: 5, stopMode: 'balanced' };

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

// A value that rounds to zero at the shown precision is shown as plain 0, never "−₹0.00" / "-0.00%".
const roundsToZero = (v, d) => Number(Number(v).toFixed(d)) === 0;

export const signedInr = v =>
    v == null || isNaN(v) ? '—' : `${v >= 0 || roundsToZero(v, 2) ? '+' : '−'}${inr(Math.abs(v))}`;

export const pct = (v, d = 2) =>
    v == null || isNaN(v) ? '—' : `${v >= 0 || roundsToZero(v, d) ? '+' : ''}${Math.abs(Number(v)) < 0.5 * 10 ** -d ? (0).toFixed(d) : Number(v).toFixed(d)}%`;

export const timeOf = iso => {
    const d = iso ? new Date(iso) : null;
    return d && !isNaN(d) ? d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata' }) : '—';
};

/** Replay grading at the user's stop: did the day's high/low touch it? */
export function replayResult(pick, stopMode) {
    const a = pick.actual;
    if (!a) return null;
    const stop = stopFor(pick, stopMode);
    const short = pick.side === 'short';
    const hit = short ? a.high >= stop : a.low <= stop;
    const exit = hit ? stop : a.close;
    const net = ((exit - pick.entry) / pick.entry) * (short ? -1 : 1) * 100 - (pick.cost_pct ?? 0);
    return { hit, exit, net };
}

/** "5m ago" / "3h ago" / "2d ago" for an ISO time; '' when it is missing or malformed. */
export function ago(iso, now) {
    const t = iso ? new Date(iso).getTime() : NaN;
    if (isNaN(t)) return '';
    const m = Math.max(0, Math.round((now - t) / 60000));
    if (m < 60) return `${m}m ago`;
    const h = Math.round(m / 60);
    return h < 24 ? `${h}h ago` : `${Math.round(h / 24)}d ago`;
}
