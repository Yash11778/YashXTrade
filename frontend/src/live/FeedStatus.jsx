import { useLive, useNow, dataAge } from './LiveFeed';

/** Market state + how fresh the data is. Shown at the top of every live page. */
export default function FeedStatus() {
    const { state, conn, error, receivedAt } = useLive();
    const now = useNow(1000);

    if (!state) {
        return (
            <div className="feed-status" role="status">
                <span className="spinner" aria-hidden="true" />
                {conn === 'error' ? error : 'Connecting to the live NSE feed…'}
            </div>
        );
    }

    const m = state.market || {};
    const age = dataAge(state, receivedAt, now);
    const errs = Object.entries(state.data?.errors || {});
    let ageClass = 'ok';
    if (m.open && age != null) ageClass = age < 60 ? 'ok' : age < 180 ? 'warn' : 'bad';

    return (
        <div className="feed-status">
            <span className={`feed-dot ${m.open ? 'on' : 'off'}`} aria-hidden="true" />
            <strong>{m.open ? 'NSE open' : (m.message || 'Market closed')}</strong>
            {m.session_day && <span className="muted">session {m.session_day}</span>}
            <span className={`feed-age ${ageClass}`}>
                {m.open
                    ? (age != null ? `prices ${age}s old` : 'waiting for prices')
                    : `last prices ${state.data?.snapshot_exchange_time || '—'}`}
            </span>
            {conn !== 'live' && <span className="feed-age warn">reconnecting…</span>}
            {errs.length > 0 && (
                <details className="feed-errors">
                    <summary>{errs.length} source issue{errs.length > 1 ? 's' : ''}</summary>
                    <ul>
                        {errs.map(([k, v]) => <li key={k}><strong>{k}</strong>: {v.error}</li>)}
                    </ul>
                </details>
            )}
        </div>
    );
}
