# YashXTrade

A private intraday desk for the Indian market (NSE). Every morning a LightGBM
model scores every liquid NSE stock at the opening auction price and lists the
ones whose expected open→close move beats their own trading costs — up to 10
to buy and 10 to short-sell — then grades every pick live against real prices.

No broker account is needed: data comes from NSE's public website endpoints
(Sensex from Yahoo, because BSE blocks API access).

## Pages

| Page | What it shows |
|---|---|
| **Quant Picks** | The model's long/short list with entry (open), 3:15 PM exit, a 3σ disaster stop (plus your own stop choice), expected return after costs, historical win rate for its score decile and the model's reasons. Position sizes and Dhan charges for your capital. |
| **Index Desk** | Nifty 50 and Sensex: levels, opening range, option-chain stats (PCR, OI walls, max pain, ATM premiums). |
| **Scorecard** | Every logged pick graded after the fact, by side, plus an entry-time study (open vs 9:15 / 9:20 / 9:30). |

## How a day works

1. **9:00–9:15 AM IST** – the model scores stocks on the pre-open auction
   prices and shows indicative picks.
2. **9:15 AM** – the picks are frozen and published to the Scorecard at the
   open price. Picks are never published after 9:30; if the server starts
   later, the day is shown as a replay only.
3. **Through the day** – every pick is graded on each market snapshot (~20 s)
   against its published 3σ disaster stop. There is no profit target.
4. **3:15 PM** – anything still open is closed at the 3:15 price.
5. **Market closed** – the model is run once on the last session using that
   day's real open and graded against the real close (a *replay*, never
   logged to the Scorecard).

On Quant Picks you can choose your own stop-loss (Safe 2% cap, Balanced 3%
cap or Wide 1.5σ) and position sizing; this changes the sizes and the
replay grading you see in the browser, not the published pick.

## The model

Research lives in `quant/` and runs on `data_daily/` (2017 → 2026, ~2,300 NSE
stocks) extended with NSE bhavcopies:

1. `research.py` — 14 literature factors (gap reversal, short-term reversal,
   momentum, volume shock, Yang–Zhang volatility, Amihud illiquidity, 52-week
   high, beta…) and a walk-forward Fama–MacBeth baseline.
2. `research_v2.py` — 27 features, walk-forward LightGBM retrained quarterly
   with an embargo, per-stock Corwin–Schultz spread costs, a locked 2025–26
   hold-out, Probabilistic / Deflated Sharpe ratios.
3. `evaluate_v2.py`, `calibrate_v2.py` — cost-aware selection and forecast
   calibration fitted on the development period only.
4. `train_final.py` — trains the deployable model (`quant_models/lgbm_v2.txt`).

Backtest of the live plan (enter at the open, exit at the close, 3σ stop,
conservative costs): about +0.5%/day on the 2025–26 hold-out, ~13 picks/day,
mostly shorts. These are backtest results with known limitations (entries at
the opening auction price, survivorship bias, many variants tried) — the live
Scorecard is the real test. Nothing here is investment advice.

## Project layout

| Path | Contents |
|---|---|
| `api/` | FastAPI app, auth routes and the live routes (`/api/live/*`). |
| `auth/` | Password hashing, signed tokens and the MongoDB connection. |
| `live/` | The live engine: NSE/Yahoo clients (`sources.py`), the scorer and pick builder (`quant_scorer.py`, `quant_desk.py`), pick tracking (`tracker.py`), Index Desk (`index_desk.py`), news (`news.py`) and the market-hours scheduler (`engine.py`). |
| `quant/` | Research and training scripts, run offline on `data_daily/`. |
| `quant_models/` | The trained LightGBM model and its calibration, loaded by the engine. |
| `frontend/` | React + Vite app (pages in `src/pages`, formatters and sizing maths in `src/live/money.js`). |
| `tests/` | Backend pytest suite; frontend tests are in `frontend/test`. |

## Run locally

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # set MONGODB_URI and JWT_SECRET
.venv/bin/uvicorn api.app:app --port 8000

cd frontend && npm install && npm run dev   # http://127.0.0.1:5173
```

### Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `MONGODB_URI` | yes | MongoDB connection string for accounts, sessions and the pick log (default `mongodb://localhost:27017`). Without it the Scorecard only covers picks since the server started. |
| `MONGODB_DB` | no | Database name (default `quantlabs`). |
| `JWT_SECRET` | yes in production | Signs login tokens. If unset, an insecure dev default is used and a warning is logged. |
| `GEMINI_API_KEY` | no | Enables the AI news read-out (mood, per-pick news verdicts). Without it, headlines still show and picks are marked model-only. |
| `CORS_ORIGINS` | no | Comma-separated browser origins allowed to call the API (e.g. your frontend URL). Defaults to any origin. |
| `LIVE_ENGINE` | no | Set to `0` to start the API without the live market-data engine (useful for auth/UI work). |

### API

All `/api/live/*` routes need a bearer token from signup/login.

| Route | Purpose |
|---|---|
| `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me` | Accounts and sessions (MongoDB). |
| `GET /api/auth/health` | Whether MongoDB is reachable. |
| `GET /api/health` | Liveness check (no auth). |
| `GET /api/live/state` | Current snapshot of the desk. |
| `GET /api/live/stream` | The same snapshot pushed as Server-Sent Events. |
| `GET /api/live/scorecard?days=30` | Graded history of published picks (`days` 1–365). |

Run the tests (also run by GitHub Actions on every push to `main`):

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

Frontend money maths (position sizing, stops, charges, INR formatting) has its own tests:

```bash
cd frontend && npm ci && npm test
```

Rebuild the model:

```bash
.venv/bin/python -m quant.research_v2 --save-preds
.venv/bin/python -m quant.evaluate_v2
.venv/bin/python -m quant.calibrate_v2
.venv/bin/python -m quant.train_final
```

The live engine needs ~3 GB of RAM while it loads daily history each morning.
