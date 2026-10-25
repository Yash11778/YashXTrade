import { useState } from 'react';
import { useLive, useNow } from './LiveFeed';

export function ago(iso, now) {
    if (!iso) return '';
    const m = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
    if (m < 60) return `${m}m ago`;
    const h = Math.round(m / 60);
    return h < 24 ? `${h}h ago` : `${Math.round(h / 24)}d ago`;
}

const MOOD = { 'risk-on': 'bull', 'risk-off': 'bear', mixed: 'side' };

/** World + Indian market news that moves the open: GIFT Nifty, USD/INR,
 *  an AI read of the mood, and the latest headlines by theme. */
export default function NewsPanel() {
    const { state } = useLive();
    const now = useNow(30000);
    const [all, setAll] = useState(false);
    const n = state?.news;
    if (!n) return null;
    const gift = n.gift_nifty, fx = n.usdinr, view = n.view;
    const heads = n.global || [];

    return (
        <div className="card news-card">
            <div className="card-title" style={{ marginBottom: 10 }}>
                World &amp; market news
                {n.updated && <span className="muted" style={{ fontSize: 12, fontWeight: 400 }}>updated {ago(n.updated, now)}</span>}
            </div>

            <div className="news-context">
                {gift?.last != null && (
                    <div><span>GIFT Nifty</span><strong>{Number(gift.last).toLocaleString('en-IN')}</strong>
                        <small className={gift.pchange >= 0 ? 'up' : 'down'}>{gift.pchange >= 0 ? '+' : ''}{gift.pchange}%</small>
                        <small className="muted">{gift.time}</small></div>
                )}
                {fx?.last != null && (
                    <div><span>USD/INR</span><strong>{fx.last}</strong><small className="muted">{fx.time}</small></div>
                )}
                {view && (
                    <div className={`mood ${MOOD[view.mood] || 'side'}`}>
                        <span>AI market mood</span>
                        <strong>{view.mood}</strong>
                        <small>{view.mood_score > 0 ? '+' : ''}{view.mood_score}</small>
                    </div>
                )}
            </div>

            {view?.drivers?.length > 0 && (
                <ul className="news-drivers">{view.drivers.map((d, i) => <li key={i}>{d}</li>)}</ul>
            )}

            <ul className="news-list">
                {heads.slice(0, all ? heads.length : 6).map((h, i) => (
                    <li key={i}>
                        <span className="tag">{h.theme}</span>
                        <a href={h.url} target="_blank" rel="noreferrer">{h.title}</a>
                        <small className="muted">{h.source} · {ago(h.time, now)}</small>
                    </li>
                ))}
            </ul>
            {heads.length > 6 && (
                <button className="pick-why" onClick={() => setAll(a => !a)}>{all ? 'Show fewer' : `Show all ${heads.length} headlines`}</button>
            )}
            <p className="live-foot" style={{ marginBottom: 0 }}>
                The model already reacts to overnight news through the opening gap. Headlines and the AI mood are context:
                they're shown and logged, but they don't change the picks, because news isn't in the backtest.
            </p>
        </div>
    );
}
