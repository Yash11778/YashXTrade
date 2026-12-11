import { useState } from 'react';
import { Link } from 'react-router-dom';
import FeedStatus from '../live/FeedStatus';
import { useLive, useNow } from '../live/LiveFeed';
import NewsPanel, { ago } from '../live/NewsPanel';
import { useSettings, planFor, topPicks, rankPicks, stopHit, replayResult, slotSize, STOP_OPTIONS, stopInfo, inr, signedInr, pct } from '../live/money';

const MODE_BANNER = { replay: 'warn', closed: 'warn', starting: '', waiting: '', auction: 'info', live: '' };

function Settings({ settings, update }) {
    return (
        <div className="live-settings">
            <div className="form-group">
                <label className="form-label" htmlFor="set-capital">Capital (₹)</label>
                <input id="set-capital" className="form-input" type="number" min="1000" step="500" value={settings.capital}
                    onChange={e => update({ capital: Math.max(0, Number(e.target.value) || 0) })} />
            </div>
            <div className="form-group">
                <label className="form-label" htmlFor="set-sizing">Position size</label>
                <select id="set-sizing" className="form-select" value={settings.sizing}
                    onChange={e => update({ sizing: e.target.value })}>
                    <option value="split">Split capital across all picks (as tested)</option>
                    <option value="risk">By risk to the stop-loss</option>
                </select>
            </div>
            {settings.sizing === 'risk' && (
                <div className="form-group">
                    <label className="form-label" htmlFor="set-risk">Risk per trade</label>
                    <select id="set-risk" className="form-select" value={settings.riskPct}
                        onChange={e => update({ riskPct: Number(e.target.value) })}>
                        {[0.5, 1, 1.5, 2].map(v => <option key={v} value={v}>{v}% of capital</option>)}
                    </select>
                </div>
            )}
            <div className="form-group">
                <label className="form-label" htmlFor="set-stop">Stop-loss</label>
                <select id="set-stop" className="form-select" value={settings.stopMode}
                    onChange={e => update({ stopMode: e.target.value })}>
                    {STOP_OPTIONS.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}
                </select>
            </div>
            <div className="form-group">
                <label className="form-label" htmlFor="set-maxpicks">Trade top</label>
                <select id="set-maxpicks" className="form-select" value={settings.maxPicks}
                    onChange={e => update({ maxPicks: Number(e.target.value) })}>
                    {[3, 5, 8, 10, 20].map(v => <option key={v} value={v}>{v} picks (confirmed first)</option>)}
                </select>
            </div>
            <div className="form-group">
                <label className="form-label" htmlFor="set-leverage">Leverage</label>
                <select id="set-leverage" className="form-select" value={settings.leverage}
                    onChange={e => update({ leverage: Number(e.target.value) })}>
                    <option value={1}>None (1×)</option>
                    <option value={2}>2×</option>
                    <option value={5}>5× (Dhan max)</option>
                </select>
            </div>
            <p className="live-hint">
                {settings.sizing === 'risk'
                    ? <>Each pick is sized so hitting its stop-loss loses about <strong>{inr(settings.capital * settings.riskPct / 100, 0)}</strong>.</>
                    : <>Each position gets {inr(slotSize(settings), 0)} (1/{settings.maxPicks} of {inr(settings.capital * settings.leverage, 0)}).
                        On days with fewer good picks the rest stays in cash, so no single stock can sink the day.</>}
                {' '}<strong>{stopInfo(settings.stopMode).label}:</strong> {stopInfo(settings.stopMode).note} — 2025–26 backtest
                with top 5 picks. Expect losing streaks: the worst stretch in 2018–24 was −16.5% before recovering.
                {settings.leverage > 1 && ' Leverage lets you trade more, which also makes losses bigger.'}
            </p>
        </div>
    );
}

function ModelCard({ model }) {
    const [open, setOpen] = useState(false);
    if (!model) return null;
    if (!model.version) return <div className="live-banner warn">Model not loaded: {model.error || 'starting…'}</div>;
    const row = (label, s) => s && (
        <tr key={label}>
            <td>{label}</td>
            <td className={s.mean_pct > 0 ? 'up' : 'down'}>{pct(s.mean_pct, 3)}</td>
            <td>{s.ann_sharpe ?? '—'}</td>
            <td>{s.win_days != null ? `${Math.round(s.win_days * 100)}%` : '—'}</td>
            <td>{s.picks ?? '—'} <small className="muted">({s.longs} L / {s.shorts} S)</small></td>
        </tr>
    );
    return (
        <div className="card model-card">
            <div className="card-title" style={{ marginBottom: 8 }}>
                Model: LightGBM on 27 quant factors
                <button className="pick-why" style={{ marginLeft: 'auto' }} aria-expanded={open} onClick={() => setOpen(o => !o)}>
                    {open ? 'Hide details' : 'How it works & how it tested'}
                </button>
            </div>
            <p className="muted" style={{ fontSize: 13 }}>
                Scores every NSE stock (₹10–₹1,000, ₹2 cr+/day turnover) at the opening auction price and predicts its
                open→close return. It lists the stocks whose prediction beats <em>their own</em> costs. Trained on{' '}
                {model.trained_from} → {model.trained_to}; daily history through {model.history_through || '—'}.
            </p>
            {open && (
                <>
                    <div className="section-label" style={{ marginTop: 12 }}>Backtest of exactly this plan (all picks, equal size, after costs)</div>
                    <div className="table-wrap"><table>
                        <thead><tr><th>Period</th><th>Avg per day</th><th>Sharpe</th><th>Winning days</th><th>Picks/day</th></tr></thead>
                        <tbody>{row('2018–2024 (development)', model.dev)}{row('2025–2026 (locked hold-out)', model.holdout)}</tbody>
                    </table></div>
                    <p className="live-foot">
                        Entry at the opening auction price, exit at the close, {model.disaster_stop_sigma}σ disaster stop, no target
                        (tight stops/targets cut the edge to almost nothing). Costs are conservative: Dhan fees plus each stock's
                        full estimated bid-ask spread. Forecasts are calibrated: the market-wide part is scaled by{' '}
                        {model.calib?.market_slope?.toFixed(2)} and the stock-specific part by {model.calib?.relative_slope?.toFixed(2)}.
                        About {model.trials} variants were tried, and the data only includes stocks listed today, so treat these as
                        upper bounds until the live Scorecard confirms them.
                    </p>
                    <div className="section-label" style={{ marginTop: 12 }}>What the model leans on most</div>
                    <ul className="pick-reasons">
                        {(model.top_features || []).map(([f, w]) => <li key={f}>{f} — {(w * 100).toFixed(1)}% of total gain</li>)}
                    </ul>
                </>
            )}
        </div>
    );
}

const TIER = {
    confirmed: { cls: 'tag-green', text: '✓ Confirmed: model + news agree' },
    model_only: { cls: 'tag', text: 'Model only (no clear news)' },
    conflict: { cls: 'tag-red', text: '⚠ News conflicts: skipped for capital' },
};

function HoldWindow({ p, live }) {
    const now = useNow(30000);
    const exit = new Date(p.exit_by);
    const mins = Math.round((exit.getTime() - now) / 60000);
    const short = p.side === 'short';
    return (
        <div className="pick-hold">
            <div>
                <strong>{short ? 'Sell' : 'Buy'} at 9:15 AM</strong> (the open) → <strong>{short ? 'buy back' : 'sell'} at 3:15 PM</strong>
                <span className="muted"> · hold about 6 hours</span>
            </div>
            {live && (mins > 0
                ? <div className="pick-countdown">{short ? 'Buy back' : 'Sell'} in {Math.floor(mins / 60)}h {mins % 60}m</div>
                : <div className="pick-countdown done">Time's up: square off now</div>)}
            <div className="muted">Don't exit early for small moves; exit before 3:15 only if the stop-loss hits.</div>
        </div>
    );
}

function PickCard({ p, rank, settings, mode, included }) {
    const [open, setOpen] = useState(false);
    const plan = planFor(p, settings, included);
    const short = p.side === 'short';
    const live = mode === 'live';
    const a = p.actual;
    const t = TIER[p.tier] || TIER.model_only;
    const hit = live && stopHit(p, settings.stopMode);

    return (
        <div className={`pick-card ${short ? 'is-short' : 'is-long'}`}>
            <div className="pick-head">
                <span className="pick-rank">#{rank}</span>
                <a className="pick-symbol" href={`https://www.nseindia.com/get-quotes/equity?symbol=${encodeURIComponent(p.symbol)}`}
                    target="_blank" rel="noreferrer">{p.symbol}</a>
                <span className={`tag ${short ? 'tag-red' : 'tag-green'}`}>{short ? 'SELL first' : 'BUY'}</span>
                <span className={`tag ${t.cls} tier-tag`}>{t.text}</span>
                <span className="pick-score" title="Expected open→close return after this stock's costs">
                    {pct(p.exp_net_pct, 2)}
                </span>
            </div>

            <div className="pick-price">
                <span className="pick-ltp">{inr(live ? p.ltp : p.entry)}</span>
                <span className="muted" style={{ fontSize: 12 }}>
                    {live ? <>open {inr(p.entry)} · <span className={p.since_open_pct >= 0 ? 'up' : 'down'}>{pct(p.since_open_pct)} for this side</span></>
                        : <>gap {pct(p.gap_pct)} vs yesterday</>}
                </span>
            </div>

            <div className="pick-plan">
                <div><span>Entry (open)</span><strong>{inr(p.entry)}</strong></div>
                <div><span>Quantity</span>
                    {included
                        ? <strong>{plan.qty} <small>({inr(plan.cost, 0)})</small>{plan.qty === 0 && <small className="down"> — 1 share costs more than its share of capital</small>}</strong>
                        : <strong className="muted">— <small>outside your top {settings.maxPicks}</small></strong>}
                </div>
                <div><span>Exit</span><strong>3:15 PM</strong></div>
                <div><span>Stop-loss</span><strong className="down">{inr(plan.stop)} <small>({short ? '+' : '−'}{plan.stopPct.toFixed(1)}%)</small></strong></div>
                <div><span>Expected at 3:15</span><strong className={plan.expected >= 0 ? 'up' : 'down'}>{signedInr(plan.expected)}</strong></div>
                <div><span>If stop hits</span><strong className="down">{signedInr(plan.loss)}</strong></div>
            </div>

            <div className="pick-model">
                Expected move {pct(p.exp_ret_pct)} − cost {p.cost_pct}% <small>({p.spread_src})</small> = <strong>{pct(p.exp_net_pct)}</strong>.
                {p.p_win != null && <> In its score decile, <strong>{Math.round(p.p_win * 100)}%</strong> of {p.hist_n?.toLocaleString('en-IN')} past cases closed in this direction.</>}
                {live && p.edge_left_pct != null && (
                    <div className={p.edge_left_pct > 0 ? 'up' : 'down'} style={{ marginTop: 4 }}>
                        {p.edge_left_pct > 0 ? `Edge left from here: ${pct(p.edge_left_pct)}` : 'Edge used up at this price — skip if not already in'}
                    </div>
                )}
            </div>

            {a && (() => {
                const r = replayResult(p, settings.stopMode);
                return (
                    <div className={`pick-actual ${r.net >= 0 ? 'good' : 'bad'}`}>
                        Actually: open {inr(a.open)} → {r.hit ? <>your stop {inr(r.exit)}</> : <>close {inr(a.close)}</>} ={' '}
                        <strong>{pct(r.net)}</strong> after costs
                    </div>
                );
            })()}
            {p.status && p.status !== 'open' && (
                <div className={`pick-actual ${p.r > 0 ? 'good' : 'bad'}`}>Closed: {p.status} at {inr(p.exit_price)} ({p.r}R)</div>
            )}
            <PickNews p={p} />
            {hit && <div className="pick-actual bad">Your stop-loss level has been reached — exit this one now.</div>}
            <HoldWindow p={p} live={live} />

            <button className="pick-why" aria-expanded={open} onClick={() => setOpen(o => !o)}>{open ? 'Hide' : 'Why the model likes it'}</button>
            {open && <ul className="pick-reasons">{(p.why || []).map((r, i) => <li key={i}>{r}</li>)}</ul>}
        </div>
    );
}

const WORD = { supports: 'up', against: 'down', neutral: 'muted', none: 'muted' };

function PickNews({ p }) {
    const now = useNow(60000);
    const v = p.news_verdict;
    const heads = p.headlines || [];
    if (!v && !heads.length && !p.news) return null;
    return (
        <div className="pick-newsbox">
            {v && (
                <div className="news-verdict">
                    <span>Own news: <strong className={WORD[v.stock_news]}>{v.stock_news ?? '—'}</strong></span>
                    <span>World news for its sector: <strong className={WORD[v.sector_impact]}>{v.sector_impact ?? '—'}</strong></span>
                    <span>News score: <strong className={v.score > 0 ? 'up' : v.score < 0 ? 'down' : 'muted'}>{v.score > 0 ? '+' : ''}{v.score ?? 0}</strong> / 2</span>
                    {v.reason && <small className="muted">{v.reason}</small>}
                </div>
            )}
            {p.news && (
                <a className="pick-news" href={p.news.url} target="_blank" rel="noreferrer">📰 NSE filing {p.news.time}: {p.news.title}</a>
            )}
            {heads.slice(0, 3).map((h, i) => (
                <a key={i} className="pick-headline" href={h.url} target="_blank" rel="noreferrer">
                    {h.title} <small className="muted">· {h.source} · {ago(h.time, now)}</small>
                </a>
            ))}
        </div>
    );
}

function Side({ title, hint, picks, settings, mode, chosen }) {
    return (
        <section style={{ marginBottom: 20 }}>
            <div className="side-title"><h2>{title}</h2><span className="muted">{hint}</span></div>
            {!picks?.length
                ? <p className="muted" style={{ fontSize: 13 }}>No stock's expected return beats its costs on this side.</p>
                : <div className="pick-grid">{rankPicks(picks).map((p, i) => <PickCard key={p.symbol} p={p} rank={i + 1} settings={settings} mode={mode} included={chosen.has(p.symbol)} />)}</div>}
        </section>
    );
}

export default function IntradayPage() {
    const { state } = useLive();
    const [settings, update] = useSettings();
    const picks = state?.picks || {};
    const today = state?.today;
    const rr = picks.replay_result && (() => {
        const avg = xs => xs.length ? xs.reduce((x, y) => x + y, 0) / xs.length : null;
        const res = side => (picks[side] || []).map(p => replayResult(p, settings.stopMode).net);
        return { long_avg_net_pct: avg(res('longs')), short_avg_net_pct: avg(res('shorts')),
                 all_avg_net_pct: avg([...res('longs'), ...res('shorts')]) };
    })();
    const all = [...(picks.longs || []), ...(picks.shorts || [])];
    const chosen = settings.sizing === 'risk' ? new Set(all.map(p => p.symbol)) : topPicks(all, settings.maxPicks);
    const nPicks = chosen.size;
    const expectedToday = all.filter(p => chosen.has(p.symbol))
        .reduce((sum, p) => sum + planFor(p, settings, true).expected, 0);

    return (
        <>
            <div className="page-header">
                <h1>Quant Picks</h1>
                <p className="muted">
                    Up to 10 stocks to buy and 10 to short-sell, chosen at the open by a model trained on 9 years of NSE
                    data. Every trade is intraday: entered at the open, squared off by 3:15 PM.
                </p>
            </div>

            <FeedStatus />
            <NewsPanel />
            <ModelCard model={state?.model} />
            <Settings settings={settings} update={update} />

            {picks.note && <div className={`live-banner ${MODE_BANNER[picks.mode] || ''}`}>{picks.note}</div>}
            {['auction', 'live', 'replay'].includes(picks.mode) && all.length > 0 && (
                <div className="live-today">
                    News check: <strong className="up">{all.filter(p => p.tier === 'confirmed').length} confirmed</strong> ·{' '}
                    {all.filter(p => p.tier === 'model_only').length} model-only ·{' '}
                    <span className="down">{all.filter(p => p.tier === 'conflict').length} conflict</span>
                    <span className="muted"> — "confirmed" means the stock's news or today's world news for its sector points the
                        same way as the model. It is not a guarantee, and its effect is measured on the Scorecard.</span>
                    {picks.mode === 'replay' && (
                        <div className="down" style={{ marginTop: 4 }}>
                            In a replay the news check uses headlines written <em>after</em> that session (hindsight), so it looks
                            better than it really is. Only the live 9:15 verdicts are a fair test.
                        </div>
                    )}
                </div>
            )}
            {['auction', 'live', 'replay'].includes(picks.mode) && nPicks > 0 && (
                <div className="live-today">
                    Model's expected result for your {nPicks} chosen picks at 3:15 PM, after charges:{' '}
                    <strong className={expectedToday >= 0 ? 'up' : 'down'}>{signedInr(expectedToday)}</strong>
                    <span className="muted"> — an average, not a promise: individual days swing well above and below it.</span>
                </div>
            )}
            {rr && (
                <div className="metrics-grid">
                    <div className="metric-card"><div className="metric-label">Replay: longs avg</div><div className={`metric-value ${rr.long_avg_net_pct > 0 ? 'positive' : 'negative'}`}>{pct(rr.long_avg_net_pct)}</div></div>
                    <div className="metric-card"><div className="metric-label">Replay: shorts avg</div><div className={`metric-value ${rr.short_avg_net_pct > 0 ? 'positive' : 'negative'}`}>{pct(rr.short_avg_net_pct)}</div></div>
                    <div className="metric-card"><div className="metric-label">Replay: all picks</div><div className={`metric-value ${rr.all_avg_net_pct > 0 ? 'positive' : 'negative'}`}>{pct(rr.all_avg_net_pct)}</div></div>
                </div>
            )}

            {today && today.total > 0 && (
                <div className="live-today">
                    Today: <strong>{today.total}</strong> picks · {today.open} open · {today.timeouts} closed at 3:15 ·{' '}
                    <span className="down">{today.stops} disaster-stopped</span>
                    {today.win_rate != null && <> · win rate <strong>{today.win_rate}%</strong> · avg {pct(today.avg_return_pct, 2)}</>}
                    {' '}<Link to="/app/scorecard">Scorecard →</Link>
                </div>
            )}

            {['auction', 'live', 'replay'].includes(picks.mode) && (
                <>
                    <Side title="Buy (long)" hint="Expected to rise from the open" picks={picks.longs} settings={settings} mode={picks.mode} chosen={chosen} />
                    <Side title="Sell first (short)" hint="Expected to fall from the open — buy back before 3:15 PM" picks={picks.shorts} settings={settings} mode={picks.mode} chosen={chosen} />
                </>
            )}

            {picks.universe != null && (
                <p className="live-foot">
                    Scored {picks.universe.toLocaleString('en-IN')} stocks: {picks.positive_long} had a positive expected long after
                    costs and {picks.positive_short} a positive expected short. Average expected open→close move across all
                    stocks today: {pct(picks.market_exp_pct, 3)}. Skipped:{' '}
                    {Object.entries(picks.rejected || {}).map(([k, v]) => `${k} (${v})`).join(', ') || 'none'}.
                </p>
            )}
            <p className="live-foot">
                Research results, not advice. Shorts are sold first and bought back the same day; if a stock locks at its
                upper circuit you can't buy it back, so 2% and 5% band stocks are never shorted here. Stocks under ASM/GSM
                surveillance are excluded. Check the <Link to="/app/scorecard">Scorecard</Link> before using real money.
            </p>
        </>
    );
}
