/**
 * StockTicker — continuously scrolling ticker of real NSE prices.
 * Fed by the live engine (indices + ~30 large caps); shows the last
 * session's closing prices when the market is shut.
 */

import { useLive } from '../live/LiveFeed';

export default function StockTicker() {
    const { state } = useLive();
    const open = Boolean(state?.market?.open);
    const ix = state?.indices || {};

    const items = [
        ix.nifty && { symbol: 'NIFTY 50', ltp: ix.nifty.last, pchange: ix.nifty.pchange },
        ix.banknifty && { symbol: 'BANK NIFTY', ltp: ix.banknifty.last, pchange: ix.banknifty.pchange },
        ix.sensex && { symbol: 'SENSEX', ltp: ix.sensex.last, pchange: ix.sensex.pchange },
        ix.vix && { symbol: 'INDIA VIX', ltp: ix.vix.last, pchange: ix.vix.pchange },
        ...(state?.ticker || []),
    ].filter(Boolean);

    const loop = [...items, ...items]; // duplicate for seamless scroll

    return (
        <div className="ticker-wrap">
            <div style={{
                flexShrink: 0,
                position: 'relative',
                zIndex: 2,
                background: 'var(--bg-card)',
                padding: '0 14px',
                borderRight: '1px solid #1e293b',
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                fontSize: 10,
                fontWeight: 700,
                letterSpacing: '.5px',
                color: open ? '#4ade80' : '#f87171',
                fontFamily: 'var(--mono)',
                whiteSpace: 'nowrap',
            }}>
                <span style={{
                    width: 6, height: 6, borderRadius: '50%',
                    background: open ? '#4ade80' : '#f87171',
                    boxShadow: open ? '0 0 6px #4ade80' : 'none',
                    display: 'inline-block',
                    flexShrink: 0,
                }} />
                {!state ? 'CONNECTING' : open ? 'NSE LIVE' : 'MKT CLOSED'}
            </div>

            <div className="ticker-track">
                {loop.map((s, i) => {
                    const up = (s.pchange ?? 0) >= 0;
                    return (
                        <span key={i} className="ticker-item">
                            <span className="ticker-symbol">{s.symbol}</span>
                            <span className="ticker-price">
                                {Number(s.ltp).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </span>
                            <span className={`ticker-change ${up ? 'up' : 'down'}`}>
                                {up ? '▲' : '▼'} {Math.abs(s.pchange ?? 0).toFixed(2)}%
                            </span>
                            <span className="ticker-sep">|</span>
                        </span>
                    );
                })}
            </div>
        </div>
    );
}
