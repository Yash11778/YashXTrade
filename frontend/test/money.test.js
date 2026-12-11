import test from 'node:test';
import assert from 'node:assert/strict';
import {
    charges, quantity, netPnl, stopFor, stopHit, slotSize, planFor,
    rankPicks, topPicks, inr, signedInr, pct, timeOf, replayResult, ago,
} from '../src/live/money.js';

const near = (a, b, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} !~ ${b}`);

test('charges: flat ₹20 brokerage cap, STT only on the sell side', () => {
    const c = charges(100000, 100000);
    // brokerage 40, STT 25, exchange 5.94, SEBI 0.2, stamp 3, GST 18% of (40+5.94+0.2)
    near(c, 40 + 25 + 5.94 + 0.2 + 3 + 0.18 * (40 + 5.94 + 0.2), 1e-6);
});

test('charges: small orders pay 0.03% brokerage instead of ₹20', () => {
    assert.ok(charges(1000, 1000) < 3);
});

test('quantity: limited by risk, by cash, and zero for bad inputs', () => {
    const s = { capital: 100000, riskPct: 1, leverage: 1 };
    assert.equal(quantity(s, 100, 98), 500);             // risk ₹1000 / ₹2 per share
    assert.equal(quantity({ ...s, riskPct: 50 }, 100, 98), 1000); // cash caps it
    assert.equal(quantity(s, 100, 100), 0);
    assert.equal(quantity(s, 0, 1), 0);
});

test('netPnl: long gains and short gains are mirrored, charges always reduce it', () => {
    assert.ok(netPnl(10, 100, 110, 'long') < 100);
    assert.ok(netPnl(10, 100, 90, 'short') < 100);
    assert.ok(netPnl(10, 100, 90, 'short') > 0);
    assert.equal(netPnl(0, 100, 110), 0);
});

test('stopFor: respects the cap and sits on the correct side', () => {
    const long = { entry: 100, side: 'long', sigma_pct: 5 };
    assert.equal(stopFor(long, 'safe'), 98);              // 1.5σ = 7.5% capped to 2%
    assert.equal(stopFor(long, 'wide'), 92.5);            // uncapped
    assert.equal(stopFor({ ...long, side: 'short' }, 'safe'), 102);
    assert.equal(stopFor({ entry: 100, side: 'long' }, 'balanced'), 97); // no sigma -> cap
});

test('stopHit: uses the worst price so far', () => {
    const p = { entry: 100, side: 'long', sigma_pct: 5 };
    assert.equal(stopHit(p, 'safe'), false);              // no worst yet
    assert.equal(stopHit({ ...p, worst: 97.9 }, 'safe'), true);
    assert.equal(stopHit({ ...p, worst: 98.5 }, 'safe'), false);
    assert.equal(stopHit({ ...p, side: 'short', worst: 102.5 }, 'safe'), true);
});

test('planFor: split sizing gives each pick 1/maxPicks of capital', () => {
    const settings = { capital: 100000, leverage: 1, maxPicks: 5, sizing: 'split', stopMode: 'safe', riskPct: 1 };
    assert.equal(slotSize(settings), 20000);
    const pick = { entry: 100, side: 'long', sigma_pct: 5, exp_ret: 0.01 };
    const plan = planFor(pick, settings);
    assert.equal(plan.qty, 200);
    assert.equal(plan.cost, 20000);
    assert.equal(plan.stop, 98);
    near(plan.stopPct, 2);
    assert.ok(plan.loss < 0 && plan.expected > 0);
    assert.equal(plan.atTarget, null);
    assert.equal(planFor(pick, settings, false).qty, 0);
});

test('rankPicks / topPicks: confirmed first, conflicts never get capital', () => {
    const picks = [
        { symbol: 'A', tier: 'model_only', exp_net_pct: 3 },
        { symbol: 'B', tier: 'conflict', exp_net_pct: 9 },
        { symbol: 'C', tier: 'confirmed', exp_net_pct: 1 },
        { symbol: 'D', tier: 'confirmed', exp_net_pct: 2 },
    ];
    assert.deepEqual(rankPicks(picks).map(p => p.symbol), ['D', 'C', 'A', 'B']);
    assert.deepEqual([...topPicks(picks, 3)], ['D', 'C', 'A']);
    assert.deepEqual([...topPicks(picks, 10)].sort(), ['A', 'C', 'D']);
});

test('formatters show a dash for missing values and use Indian digit grouping', () => {
    assert.equal(inr(null), '—');
    assert.equal(inr(NaN), '—');
    assert.equal(inr(1234567.5), '₹12,34,567.50');
    assert.equal(signedInr(-250), '−₹250.00');
    assert.equal(signedInr(250), '+₹250.00');
    assert.equal(pct(1.234), '+1.23%');
    assert.equal(pct(-0.5, 1), '-0.5%');
    assert.equal(pct(undefined), '—');
    assert.equal(timeOf(null), '—');
    assert.equal(timeOf('garbage'), '—');
});

test('values that round to zero are not shown with a minus sign', () => {
    assert.equal(pct(-0.001), '+0.00%');
    assert.equal(pct(-0.004, 2), '+0.00%');
    assert.equal(pct(-0.006, 2), '-0.01%');
    assert.equal(signedInr(-0.004), '+₹0.00');
    assert.equal(signedInr(-0.01), '−₹0.01');
});

test('replayResult: a touched stop exits at the stop, otherwise at the close', () => {
    const pick = { entry: 100, side: 'long', sigma_pct: 5, cost_pct: 0.1 };
    assert.equal(replayResult(pick, 'safe'), null);
    const hit = replayResult({ ...pick, actual: { high: 101, low: 97, close: 100 } }, 'safe');
    assert.deepEqual([hit.hit, hit.exit], [true, 98]);
    near(hit.net, -2.1);
    const held = replayResult({ ...pick, actual: { high: 103, low: 99, close: 102 } }, 'safe');
    assert.deepEqual([held.hit, held.exit], [false, 102]);
    near(held.net, 1.9);
});

test('ago: minutes, hours, days, never in the future, blank for bad input', () => {
    const now = Date.parse('2026-01-05T10:00:00Z');
    assert.equal(ago('2026-01-05T09:55:00Z', now), '5m ago');
    assert.equal(ago('2026-01-05T07:00:00Z', now), '3h ago');
    assert.equal(ago('2026-01-03T10:00:00Z', now), '2d ago');
    assert.equal(ago('2026-01-05T10:05:00Z', now), '0m ago');
    assert.equal(ago(null, now), '');
    assert.equal(ago('garbage', now), '');
});
