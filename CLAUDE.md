# CLAUDE.md — CentralizedAlgoSystem

Guidance for Claude (and any coding agent) working in this repo. Read this first, then
`README.md` and `SYSTEM_DETAILED_GUIDE.md` for depth.

## What this is

A control plane for algorithmic trading plus the strategies themselves.

- **Frontend** `frontend/` — React 18 + TypeScript + Vite + TanStack Query. Talks only to `/api/*`. Served from S3 + CloudFront in production.
- **Backend** `trading/api/` — FastAPI (`trading.api.app:create_app --factory`):
  - JWT auth and RBAC (`viewer` / `trader` / `operator` / `admin`);
  - strategy registry, heartbeats, logs and P&L;
  - market data;
  - the AI Research engines;
  - the **Stocks Research Engine**.
- **Execution plane** `trading/algos/*` — strategy processes run by `trading/agent/trading_agent.py` on Strategy EC2s (via Lambda → SSM).
- **Data** — PostgreSQL in production; SQLite for tests. Schema changes go through Alembic (`alembic/versions/`).

## Non-negotiables

1. **Paper by default.** Nothing places a real order unless `TRADING_MODE=live`. NiftyEdgePortfolio also needs `NEP_LIVE=true`. Never flip these in code, tests or config.
2. **Secrets.** Credentials live only in environment variables (`trading/.env`, never committed). Never print, log or commit a key or token. `.gitignore` and `secret-scan.yml` enforce this.
3. **Kite MCP / broker APIs are read-only** for agents. No order placement from tooling.
4. **Git.**
   - Branch first (`feature/<name>` or `fix/<name>`), never commit to `main`.
   - Commit or push only when asked.
   - Open a PR; don't merge it yourself.
5. **Don't overwrite user-owned files** (strategy configs, `.env`, data folders). Add new files or make surgical edits instead.
6. **Feature flags.** Optional or heavy subsystems are opt-in through env flags read in `trading/core/config.py` (`load_settings()`). New background work follows the same pattern and must never block API startup: wrap it in try/except plus `logger.exception`.

## Commands

```bash
pip install -r requirements-dev.txt          # runtime + pytest
pytest                                       # hermetic: temp SQLite, network blocked
pytest tests/stocks_research -q              # one area
alembic upgrade head                         # apply migrations
uvicorn trading.api.app:create_app --factory --reload --port 8000

cd frontend && npm install
npm run typecheck && npm test && npm run build
npm run dev                                  # Vite dev server, proxies /api
```

## Conventions

### Backend
- **Settings:** add new env vars as fields on `Settings` in `trading/core/config.py`, using the `_env_bool` / `_env_int` helpers. Don't read `os.environ` directly in feature code.
- **Routers:** a module-level `router = APIRouter(prefix=..., dependencies=[Depends(enforce_rate_limit)])`. Guard each endpoint with `require_permission(Permission.X)`. Register the router in `create_app()` with `prefix="/api"`.
- **Models:** each feature keeps its own `models.py` on the shared `Base` (`trading/database/connection.py`). Import it inside `init_db()` so tests create the tables. Ship an Alembic migration alongside it; set `down_revision` to the current head (`alembic heads`).
- **Background jobs:**
  - The database is the single source of truth for job state (QUEUED → RUNNING → COMPLETED / FAILED). Never keep a second in-memory store.
  - At startup, mark any run left RUNNING as FAILED with reason `INTERRUPTED`; see `recover_interrupted_jobs()` in `trading/ai_research/service.py`.
- **External data (yfinance, NSE, brokers):**
  - Import lazily inside functions, so the package and tests import without the dependency or the network.
  - Put all network I/O behind a small fetcher interface. Keep the maths (scoring, indicators) in pure functions.
- **Logging:** use `get_logger()` / `log_event()` from `trading/common/logger.py`.

### Tests
- `tests/conftest.py` blocks all non-loopback sockets. Never hit Yahoo or NSE in tests; inject fake fetchers.
- API tests use the `client`, `bearer(role=...)` and `db_session` fixtures from `tests/api/conftest.py`.

### Frontend
- **Adding a page:** the page goes in `src/pages/XPage.tsx`, the API client in `src/api/x.ts` (always `apiRequest<T>()` from `client.ts`), and hooks in `src/api/xHooks.ts`. Register it in `NAV_ROUTES` in `src/routes.tsx`; the routes are generated from there.
- **Polling:** use TanStack Query's `refetchInterval`, and return `false` once a job is terminal.
- **Styling:** reuse the classes in `src/index.css` (`card`, `table-wrap`, `stat-tiles`, `toolbar`, `badge`, `pos`/`neg`) and the `PageHeader` / `Loading` / `ErrorState` / `EmptyState` components. No new UI libraries without asking.
- **Formatting:** use the helpers in `src/lib/format.ts`. Display times in IST.

## Map of key areas

| Area | Where |
|---|---|
| App factory, lifespan, router registration | `trading/api/app.py` |
| Auth / RBAC | `trading/api/deps.py`, `trading/api/security/` |
| Settings | `trading/core/config.py` |
| Strategies | `trading/algos/<Name>/` (NiftyEdgePortfolio, ETF_Momentum, …) |
| AI Research (TradingAgents) | `trading/ai_research/`, page `AiResearchPage.tsx` |
| Straddle Pulse | `trading/api/straddle_pulse_routes.py`, `components/straddle-pulse/` |
| **Stocks Research Engine** | `trading/stocks_research/`, page `StocksResearchEnginePage.tsx` |

## Stocks Research Engine (page: "Stocks Research Engine", route `/stocks-research`)

**Purpose.** A screener that ranks stocks by three rules, all of which must pass:
- a fundamentals **quality score ≥ 6.5 / 10**;
- a **volume spike**: last session's volume > 2× the average of the previous 20 sessions;
- **RSI(14, daily, Wilder) > 50**.

Results are ranked by score, with volume ratio as the tiebreak. Each row shows ticker, name, price, P/E, score, volume ratio and RSI. The UI follows the NIFTY 50 scorecard design: band-count tiles, filter pills plus a search box, sortable columns, and a colour-coded metric grid (green = 1, amber = 0.5, red = 0).

**Universes.**
- `NSE`: the Nifty 500 constituents (NSE `ind_nifty500list.csv`, cached; override the source with `STOCKS_RESEARCH_NIFTY500_CSV`). Yahoo symbols are `<SYM>.NS`.
- `NSE` can also scan only the stocks you search for (`universe=CUSTOM`, ≤ 100).
- `US`: only the stocks the user searches for (≤ 100). There is deliberately no full-exchange scan.
- **Search:** `GET /api/stocks-research/search?q=&market=` finds stocks by company name or ticker. It uses Yahoo search, falls back to the Nifty 500 list for NSE, and is cached for 10 minutes.
- **Searched lists:** `show_all=true` lists every searched stock with ✓/✗ for each rule (`passes`, `passed_all`). Full passes are ranked first.

**Score.** This is the Study-to-Win "Master Method" stage-1 checklist (10 metrics, 1 point each), adapted to yfinance data:
- Points per metric: **0.5** if the multi-year baseline and the latest value both pass the benchmark, plus **0.5** if the latest value is also at least as good as the baseline.
- yfinance gives ~4 annual years, so "5-year" means the average or CAGR of the years available.
- Non-financials (10 metrics):
  - sales growth ≥ 10%;
  - profit growth ≥ 10%;
  - OPM ≥ 15%;
  - ROE ≥ 15%;
  - ROCE ≥ 15%;
  - D/E ≤ 1;
  - current ratio ≥ 1.5;
  - interest cover ≥ 3×;
  - PEG ≤ 1 (≤ 1.5 earns half);
  - ROA ≥ 8%.
- Financials (banks, insurers, capital markets): 5 metrics, namely sales, profit, ROE, PEG and ROA (bank ≥ 1%, other financials ≥ 2%). The total is scaled to 10.
- A metric with missing data scores 0 and is reported as `null`. The UI shows how many metrics had data.

**Running.**
- Manual: the **Run scan** button calls `POST /api/stocks-research/scans`.
- Scheduled, opt-in:
  - `STOCKS_RESEARCH_SCHEDULE_ENABLED=true` runs the NSE scan daily (Mon–Fri) at `STOCKS_RESEARCH_NSE_RUN_TIME` (default 16:15 IST).
  - US runs only if `STOCKS_RESEARCH_US_WATCHLIST` is set, at `STOCKS_RESEARCH_US_RUN_TIME` (default 03:00 IST).

**Caching.** Fundamentals are cached in `stock_fundamentals` for `STOCKS_RESEARCH_FUNDAMENTALS_TTL_DAYS` (default 7). Prices, volume and RSI are fetched fresh on every scan.

**Code layout** (`trading/stocks_research/`):
- `scoring.py`, `technicals.py`: pure functions, unit-tested;
- `fetchers.py`: yfinance + NSE I/O, lazily imported;
- `engine.py`: orchestration and filters;
- `models.py`, `repository.py`, `service.py`: DB-backed jobs, scheduler, interrupted-run recovery;
- `router.py`: the endpoints under `/api/stocks-research`.

**Quick check without the API or database** (needs internet access to Yahoo and NSE):
`python -m trading.stocks_research --market US --tickers AAPL,MSFT` or `python -m trading.stocks_research --market NSE --top 20`.

**Deploy steps:**
1. `pip install -r requirements.txt` (adds yfinance).
2. `alembic upgrade head` (revision `c9d0e1f2a3b4`).
3. Optionally set the `STOCKS_RESEARCH_*` env vars.
4. Restart the backend.
5. Rebuild and deploy the frontend.

**Not investment advice.** The page says so. Keep that line.
