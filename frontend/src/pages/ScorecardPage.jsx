import { useCallback, useEffect, useMemo, useState } from 'react';
import { API_BASE } from '../config';
import { getToken } from '../auth';
import { useSettings, quantity, netPnl, topPicks, stopFor, stopHit, stopInfo, slotSize, inr, signedInr, pct, timeOf } from '../live/money';

const MIN_SAMPLE = 30;
const STATUS = {
    target: { cls: 'tag-green', text: 'Target' },
    stop: { cls: 'tag-red', text: 'Disaster stop' },
    timeout: { cls: 'tag-yellow', text: 'Closed 3:15' },
    open: { cls: '', text: 'Open' },
};

export default function ScorecardPage() {
    const [settings] = useSettings();
    const [days, setDays] = useState(30);
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(false);

    const load = useCallback(async () => {
        setLoading(true); setError('');
        try {
            const res = await fetch(`${API_BASE}/api/live/scorecard?days=${days}`, {
                headers: { Authorization: `Bearer ${getToken()}` },
            });
            // A gateway error (e.g. the server restarting) returns HTML, not JSON.
            const json = await res.json().catch(() => null);
            if (!res.ok) {
                if (res.status === 401) throw new Error('Your session has expired — please sign in again.');
                throw new Error(json?.detail || `The server answered ${res.status}. It may be restarting — try again in a minute.`);
            }
            if (!json) throw new Error('The server sent an unreadable response. Try again in a minute.');
            setData(json);
        } catch (e) {
            setError(e instanceof TypeError ? 'Could not reach the server. Check your connection and try again.' : e.message);
        }
        finally { setLoading(false); }
    }, [days]);

    useEffect(() => { load(); }, [load]);

    // Rupee results at *your* capital/risk settings, after Dhan charges.
    const money = useMemo(() => {
        // Same allocation as the Picks page: in split mode only each day's top
        // `maxPicks` by expected edge get capital.
        const byDay = {};
        for (const p of data?.picks || []) (byDay[p.date] ||= []).push(p);
        const chosen = new Set();
        for (const [day, list] of Object.entries(byDay)) {
            for (const sym of topPicks(list, settings.maxPicks)) chosen.add(`${day}:${sym}`);
        }
        const done = (data?.picks || []).filter(p => p.exit_price != null);
        const k = settings.stopMode;
        const rows = done.map(p => {
            const key = `${p.date}:${p.symbol}`;
            const stop = stopFor(p, k);
            // Re-grade with *your* stop-loss using the worst price the pick reached.
            const stopped = stopHit(p, k);
            const exit = stopped ? stop : p.exit_price;
            let qty = 0;
            if (settings.sizing === 'risk') qty = quantity(settings, p.entry, stop);
            else if (chosen.has(key)) qty = Math.floor(slotSize(settings) / p.entry);
            const ret = ((exit - p.entry) / p.entry) * (p.side === 'short' ? -1 : 1) * 100;
            return { ...p, qty, stopped, exitK: exit, retK: ret, net: netPnl(qty, p.entry, exit, p.side) };
        });
        const total = rows.reduce((s, r) => s + r.net, 0);
        const avgRet = rows.length ? rows.reduce((s, r) => s + r.retK, 0) / rows.length : null;
        const winRate = rows.length ? rows.filter(r => r.retK > 0).length / rows.length * 100 : null;
        return { byId: Object.fromEntries(rows.map(r => [`${r.date}:${r.symbol}`, r])), total, n: rows.length,
                 avgRet, winRate, stoppedN: rows.filter(r => r.stopped).length };
    }, [data, settings]);

    const s = data?.summary;
    let verdict = null;
    if (s) {
        if (s.resolved < MIN_SAMPLE) {
            verdict = { cls: '', text: `Not enough data yet: ${s.resolved} of ${MIN_SAMPLE} picks graded. Keep watching before using real money.` };
        } else if (money.total > 0) {
            verdict = { cls: 'good', text: `Positive so far over ${s.resolved} graded picks at your settings (after charges). Past results can still change.` };
        } else {
            verdict = { cls: 'bad', text: `Losing over ${s.resolved} graded picks at your settings (after charges). Don't trade it with money as it stands.` };
        }
    }

    return (
        <>
            <div className="page-header">
                <h1>Scorecard</h1>
                <p className="muted">
                    Every model pick is logged at 9:15 and graded against live prices as if entered at the open and squared
                    off at 3:15 PM (or at its disaster stop). This is how you find out whether the backtest holds up live.
                </p>
            </div>

            <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginBottom: 16, flexWrap: 'wrap' }}>
                <select className="form-select" style={{ width: 'auto' }} aria-label="Period to show" value={days} onChange={e => setDays(Number(e.target.value))}>
                    <option value={7}>Last 7 days</option>
                    <option value={30}>Last 30 days</option>
                    <option value={90}>Last 90 days</option>
                    <option value={365}>Last year</option>
                </select>
                <button className="btn btn-ghost btn-sm" onClick={load} disabled={loading} aria-busy={loading}>{loading ? 'Loading…' : '↻ Refresh'}</button>
                <span className="muted" style={{ fontSize: 12 }}>
                    Graded with your stop-loss ({stopInfo(settings.stopMode).label}). ₹ figures use {inr(settings.capital, 0)} capital, {settings.leverage}× leverage,{' '}
                    {settings.sizing === 'risk' ? `${settings.riskPct}% risk per pick` : `split across each day's top ${settings.maxPicks} picks`}.
                </span>
            </div>

            {error && <div className="error-box" role="alert">{error}</div>}
            {loading && !data && !error && <p className="muted" role="status">Loading the scorecard…</p>}
            <p className="muted" style={{ fontSize: 12, marginBottom: 12 }}>
                Days when the server wasn't running at 9:15 are graded from NSE's end-of-day file (marked EOD, exit at the
                3:30 close) so no day is skipped. They're left out of the entry-time and news comparisons.
            </p>
            {data && !data.db_ok && (
                <div className="live-banner warn">MongoDB isn't reachable, so this only covers picks since the server started.</div>
            )}
            {verdict && <div className={`live-banner ${verdict.cls}`}>{verdict.text}</div>}

            {s && (
                <div className="metrics-grid">
                    <div className="metric-card"><div className="metric-label">Graded picks</div><div className="metric-value">{s.resolved}</div></div>
                    <div className="metric-card"><div className="metric-label">Win rate</div><div className="metric-value">{money.winRate != null ? `${money.winRate.toFixed(1)}%` : '—'}</div></div>
                    <div className="metric-card"><div className="metric-label">Avg return per pick</div><div className={`metric-value ${money.avgRet > 0 ? 'positive' : money.avgRet < 0 ? 'negative' : ''}`}>{money.avgRet != null ? pct(money.avgRet, 2) : '—'}</div></div>
                    <div className="metric-card"><div className="metric-label">Net P&amp;L (your size)</div><div className={`metric-value ${money.total > 0 ? 'positive' : money.total < 0 ? 'negative' : ''}`}>{money.n ? signedInr(money.total) : '—'}</div></div>
                    <div className="metric-card"><div className="metric-label">Closed 3:15 / Stopped</div><div className="metric-value" style={{ fontSize: 16 }}>{money.n - money.stoppedN} / {money.stoppedN}</div></div>
                </div>
            )}

            {s && Object.keys(s.by_side || {}).length > 0 && (
                <div className="card">
                    <div className="card-title">Long vs short</div>
                    <div className="table-wrap"><table aria-label="Long vs short results">
                        <thead><tr><th>Side</th><th>Graded</th><th>Win rate</th><th>Avg return per trade</th></tr></thead>
                        <tbody>{Object.entries(s.by_side).map(([k, v]) => (
                            <tr key={k}><td>{k === 'short' ? 'Short (sell first)' : 'Long (buy)'}</td><td>{v.n}</td><td>{v.win_rate}%</td>
                                <td className={v.avg_return_pct > 0 ? 'up' : 'down'}>{pct(v.avg_return_pct, 3)}</td></tr>
                        ))}</tbody>
                    </table></div>
                </div>
            )}

            {s && Object.keys(s.by_news || {}).length > 0 && (
                <div className="card">
                    <div className="card-title">Do news-confirmed picks really win more?</div>
                    <p className="muted" style={{ fontSize: 13, marginBottom: 10 }}>
                        Each pick's news check is saved at 9:15. If "confirmed" clearly beats "model only" and "conflict" over
                        many days, the news filter is earning its place; if not, it's noise.
                    </p>
                    <div className="table-wrap"><table aria-label="Results by news check">
                        <thead><tr><th>News check at 9:15</th><th>Graded</th><th>Win rate</th><th>Avg return (3σ stop)</th></tr></thead>
                        <tbody>{Object.entries(s.by_news).map(([k, v]) => (
                            <tr key={k}><td>{{ confirmed: '✓ Confirmed', model_only: 'Model only', conflict: '⚠ Conflict' }[k] || k}</td><td>{v.n}</td><td>{v.win_rate}%</td>
                                <td className={v.avg_return_pct > 0 ? 'up' : 'down'}>{pct(v.avg_return_pct, 3)}</td></tr>
                        ))}</tbody>
                    </table></div>
                </div>
            )}

            {s?.entry_study && (
                <div className="card">
                    <div className="card-title">Does the edge survive after the open?</div>
                    <p className="muted" style={{ fontSize: 13, marginBottom: 10 }}>
                        The backtest entered at the opening auction price. This measures every pick from each later entry time
                        to 3:15 PM (after ≈0.13% fees and slippage). If the later rows are much worse than "Open", you need to
                        enter in the 9:00–9:08 pre-open auction to get the edge.
                    </p>
                    <div className="table-wrap"><table aria-label="Results by entry time">
                        <thead><tr><th>Entry at</th><th>Picks measured</th><th>Avg result to 3:15</th><th>Win rate</th></tr></thead>
                        <tbody>{[['open', 'Open (auction)'], ['0915', '9:15'], ['0920', '9:20'], ['0930', '9:30']].map(([k, label]) => {
                            const e = s.entry_study[k] || {};
                            return (
                                <tr key={k}><td>{label}</td><td>{e.n ?? 0}</td>
                                    <td className={e.mean_pct > 0 ? 'up' : e.mean_pct < 0 ? 'down' : ''}>{e.mean_pct != null ? pct(e.mean_pct, 3) : '—'}</td>
                                    <td>{e.win_rate != null ? `${e.win_rate}%` : '—'}</td></tr>
                            );
                        })}</tbody>
                    </table></div>
                </div>
            )}

            {data?.days?.length > 0 && (
                <div className="card">
                    <div className="card-title">By day</div>
                    <div className="table-wrap"><table aria-label="Results by day">
                        <thead><tr><th>Date</th><th>Picks</th><th>Closed 3:15</th><th>Stopped</th><th>Win rate</th><th>Avg return</th></tr></thead>
                        <tbody>{data.days.map(d => (
                            <tr key={d.date}><td>{d.date}</td><td>{d.total}</td><td>{d.timeouts}</td><td>{d.stops}</td>
                                <td>{d.win_rate != null ? `${d.win_rate}%` : '—'}</td><td>{pct(d.avg_return_pct, 2)}</td></tr>
                        ))}</tbody>
                    </table></div>
                </div>
            )}

            <div className="card">
                <div className="card-title">All picks</div>
                {!data?.picks?.length ? (
                    <p className="muted">No picks logged yet. The model's picks are logged at 9:15 on each trading day the server is running.</p>
                ) : (
                    <div className="table-wrap"><table aria-label="All logged picks">
                        <thead><tr><th>Date</th><th>Time</th><th>Stock</th><th>Side</th><th>Exp. net</th><th>Entry</th><th>Stop</th><th>Exit</th><th>Result</th><th>Net (your size)</th></tr></thead>
                        <tbody>{data.picks.map(p => {
                            const m = money.byId[`${p.date}:${p.symbol}`];
                            const st = STATUS[p.status] || STATUS.open;
                            return (
                                <tr key={`${p.date}:${p.symbol}`}>
                                    <td>{p.date}</td><td>{timeOf(p.published_at)}</td><td><strong>{p.symbol}</strong></td>
                                    <td>{p.side === 'short' ? 'Short' : 'Long'}{p.source === 'replay' && <small className="muted" title="Server wasn't running: graded from NSE's end-of-day file, exit at the 3:30 close"> · EOD</small>}</td><td>{pct(p.exp_net_pct)}</td><td>{inr(p.entry)}</td>
                                    <td>{inr(p.stop)}</td>
                                    <td>{m ? <>{inr(m.exitK)} <small>{m.stopped ? 'your stop' : timeOf(p.exit_at)}</small></> : '—'}</td>
                                    <td><span className={`tag ${st.cls}`}>{st.text}</span></td>
                                    <td className={m ? (m.net >= 0 ? 'up' : 'down') : ''}>{m ? signedInr(m.net) : '—'}{p.return_pct != null && <small> ({pct(p.return_pct)})</small>}</td>
                                </tr>
                            );
                        })}</tbody>
                    </table></div>
                )}
            </div>
            <p className="live-foot">
                Grading uses the price seen at each market snapshot (about every 20 seconds), so a very brief spike to the
                target or stop between two snapshots can be missed.
            </p>
        </>
    );
}
