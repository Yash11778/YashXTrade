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
export function planFor(pick, settings, nPicks = 1, included = true) {
    let qty = 0;
    if (included) {
        qty = settings.sizing === 'risk'
            ? quantity(settings, pick.entry, pick.stop)
            : Math.floor((settings.capital * settings.leverage) / Math.max(1, nPicks) / pick.entry);
    }
    const move = (pick.exp_ret ?? 0) * (pick.side === 'short' ? -1 : 1);
    return {
        qty,
        cost: qty * pick.entry,
        expected: netPnl(qty, pick.entry, pick.entry * (1 + move), pick.side),
        atTarget: pick.target != null ? netPnl(qty, pick.entry, pick.target, pick.side) : null,
        loss: netPnl(qty, pick.entry, pick.stop, pick.side),
    };
}

const KEY = 'live_settings';
const DEFAULTS = { capital: 10000, riskPct: 1, leverage: 1, sizing: 'split', maxPicks: 5 };

function load() {
    try {
        return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || '{}') };
    } catch {
        return DEFAULTS;
    }
}

/** The `maxPicks` picks with the biggest expected edge after costs get capital. */
export function topPicks(picks, maxPicks) {
    const ranked = [...picks].sort((a, b) => (b.exp_net_pct ?? 0) - (a.exp_net_pct ?? 0));
    return new Set(ranked.slice(0, maxPicks).map(p => p.symbol));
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
