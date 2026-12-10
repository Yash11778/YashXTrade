import FeedStatus from '../live/FeedStatus';
import { useLive } from '../live/LiveFeed';
import { inr, pct } from '../live/money';

const num = (v, d = 2) => (v == null || isNaN(v) ? '—' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: d }));

function Bias({ bias, score, votes }) {
    const cls = bias === 'BULLISH' ? 'bull' : bias === 'BEARISH' ? 'bear' : 'side';
    return (
        <div className={`bias ${cls}`} role="status">
            <div className="bias-label">{bias === 'SIDEWAYS' ? 'SIDEWAYS — no trade' : bias}</div>
            {score != null && <div className="bias-score">{score > 0 ? '+' : ''}{score} of {votes} signals</div>}
        </div>
    );
}

function Idea({ idea }) {
    if (!idea) return null;
    if (idea.action === 'No trade') {
        return <div className="idea none"><strong>No trade.</strong> {idea.note}</div>;
    }
    return (
        <div className={`idea ${idea.action === 'Buy CE' ? 'bull' : 'bear'}`}>
            <div className="idea-title">{idea.action}: {idea.option}{idea.expiry && <small> · expiry {idea.expiry}</small>}</div>
            <div className="idea-grid">
                <div><span>Premium</span><strong>{idea.premium != null ? inr(idea.premium) : 'check in Dhan'}</strong></div>
                <div><span>Lot size</span><strong>{idea.lot ?? 'check in Dhan'}</strong></div>
                <div><span>Cost of 1 lot</span><strong>{idea.cost != null ? inr(idea.cost, 0) : '—'}</strong></div>
                <div><span>Worst case</span><strong className="down">{idea.max_loss != null ? `−${inr(idea.max_loss, 0)}` : 'whole premium'}</strong></div>
                <div><span>Wrong if index crosses</span><strong>{num(idea.invalidation)}</strong></div>
                <div><span>Index target</span><strong>{num(idea.target_level)}</strong></div>
                {idea.approx_loss_at_invalidation != null && (
                    <div><span>≈ loss at that level</span><strong className="down">−{inr(idea.approx_loss_at_invalidation, 0)}</strong></div>
                )}
                {idea.approx_gain_at_target != null && (
                    <div><span>≈ gain at target</span><strong className="up">+{inr(idea.approx_gain_at_target, 0)}</strong></div>
                )}
            </div>
            <p className="idea-note">{idea.note}</p>
        </div>
    );
}

function DeskCard({ d, open, name, error, ready }) {
    if (!d) {
        return (
            <div className="card desk-card">
                <h2 style={{ fontSize: 18, marginBottom: 8 }}>{name}</h2>
                {error ? (
                    <p className="muted" role="alert" style={{ fontSize: 13 }}>
                        Unavailable right now — {error}. It retries automatically; nothing is shown rather than old numbers.
                    </p>
                ) : ready ? (
                    <p className="muted" style={{ fontSize: 13 }}>No data for this session yet.</p>
                ) : <span role="status"><span className="spinner" aria-hidden="true" /> Loading…</span>}
            </div>
        );
    }
    const pv = d.pivots, pr = d.prev, oc = d.oc;
    return (
        <div className="card desk-card">
            <div className="desk-head">
                <h2>{d.name}</h2>
                <div className="desk-spot">{num(d.spot)}</div>
                <div className={d.pchange >= 0 ? 'up' : 'down'}>{d.change != null ? `${d.change >= 0 ? '+' : ''}${num(d.change)}` : ''} ({pct(d.pchange)})</div>
            </div>
            <div className="muted desk-sub">
                as of {d.updated || '—'}
                {open && d.data_age_s != null && ` · ${d.data_age_s}s old`}
                {d.stale && <span className="tag tag-yellow" style={{ marginLeft: 8 }}>stale — source not responding</span>}
            </div>

            <Bias bias={d.bias} score={d.score} votes={d.votes?.length || 0} />
            <Idea idea={d.idea} />
            {(d.warnings || []).map((w, i) => <div key={i} className="pick-warn">⚠ {w}</div>)}

            <div className="section-label" style={{ marginTop: 16 }}>Signals</div>
            <ul className="votes">
                {(d.votes || []).map(v => (
                    <li key={v.label}>
                        <span className={`vote ${v.vote > 0 ? 'up' : v.vote < 0 ? 'down' : 'muted'}`}
                              role="img" aria-label={v.vote > 0 ? 'bullish' : v.vote < 0 ? 'bearish' : 'neutral'}>
                            {v.vote > 0 ? '▲' : v.vote < 0 ? '▼' : '•'}
                        </span>
                        <span>{v.label}</span><span className="muted">{v.detail}</span>
                    </li>
                ))}
            </ul>

            <div className="section-label" style={{ marginTop: 16 }}>Levels</div>
            <div className="levels">
                <div><span>Day high / low</span><strong>{num(d.high)} / {num(d.low)}</strong></div>
                <div><span>Opening range</span><strong>{num(d.orl)} – {num(d.orh)}</strong></div>
                {pr && <div><span>Prev day H / L / C</span><strong>{num(pr.high)} / {num(pr.low)} / {num(pr.close)}</strong></div>}
                {pv && <div><span>Resistance R1 / R2</span><strong>{num(pv.R1)} / {num(pv.R2)}</strong></div>}
                {pv && <div><span>Pivot</span><strong>{num(pv.P)}</strong></div>}
                {pv && <div><span>Support S1 / S2</span><strong>{num(pv.S1)} / {num(pv.S2)}</strong></div>}
                {d.supertrend && <div><span>5-min Supertrend</span><strong className={d.supertrend.dir > 0 ? 'up' : 'down'}>{num(d.supertrend.line)}</strong></div>}
            </div>

            {oc && (
                <>
                    <div className="section-label" style={{ marginTop: 16 }}>Option chain · {oc.expiry}</div>
                    <div className="levels">
                        <div><span>Put/Call ratio</span><strong>{oc.pcr ?? '—'}</strong></div>
                        <div><span>Biggest call OI (ceiling)</span><strong>{num(oc.call_wall, 0)}</strong></div>
                        <div><span>Biggest put OI (floor)</span><strong>{num(oc.put_wall, 0)}</strong></div>
                        <div><span>Max pain</span><strong>{num(oc.max_pain, 0)}</strong></div>
                        <div><span>ATM {num(oc.atm, 0)} CE</span><strong>{inr(oc.atm_ce?.ltp)} <small>IV {oc.atm_ce?.iv ?? '—'}</small></strong></div>
                        <div><span>ATM {num(oc.atm, 0)} PE</span><strong>{inr(oc.atm_pe?.ltp)} <small>IV {oc.atm_pe?.iv ?? '—'}</small></strong></div>
                    </div>
                </>
            )}
            {d.note && <p className="live-foot">{d.note}</p>}
        </div>
    );
}

export default function IndexDeskPage() {
    const { state } = useLive();
    const desk = state?.desk || {};
    const ix = state?.indices || {};
    const open = state?.market?.open;
    const errors = state?.data?.errors || {};

    return (
        <>
            <div className="page-header">
                <h1>Index Desk: Nifty &amp; Sensex</h1>
                <p className="muted">
                    Direction read-out from up to six simple signals. It only suggests an option when most of them agree —
                    otherwise the answer is <strong>no trade</strong>.
                </p>
            </div>
            <FeedStatus />

            <div className="metrics-grid">
                {[['Nifty 50', ix.nifty], ['Bank Nifty', ix.banknifty], ['Sensex', ix.sensex], ['India VIX', ix.vix]].map(([k, v]) => (
                    <div className="metric-card" key={k}>
                        <div className="metric-label">{k}</div>
                        <div className="metric-value">{v ? num(v.last) : '—'}</div>
                        {v && <div className={v.pchange >= 0 ? 'up' : 'down'} style={{ fontSize: 12 }}>{pct(v.pchange)}</div>}
                    </div>
                ))}
            </div>

            <div className="desk-grid">
                <DeskCard d={desk.nifty} open={open} name="Nifty 50" ready={Boolean(state)} error={errors.desk?.error} />
                <DeskCard d={desk.sensex} open={open} name="Sensex" ready={Boolean(state)} error={errors.sensex?.error} />
            </div>

            <p className="live-foot">
                Options can lose their whole premium in minutes, especially on expiry day. SEBI's study of F&amp;O traders found
                about 9 in 10 individuals lost money. The "≈" figures assume an at-the-money option moves about half as many
                points as the index; real moves differ.
            </p>
        </>
    );
}
