"""
SensexEdgePortfolio (SEP) configuration.

SEP runs SENSEX option strategies on the SAME engine as NiftyEdgePortfolio (NEP):
engine, broker, feed, risk guard, journal and state code are imported from
../NiftyEdgePortfolio; only this config and the strategies/ folder are SEP's own.
Everything not overridden here (order handling, retries, Telegram, schedule,
credentials loading) is inherited from NEP's config so the two never drift apart.

Strategy rules come from the SENSEX research (Obsidian/SENSEX/SENSEX_RESEARCH,
REGISTRY P60/P61). Read the README before changing a number.
"""
import importlib.util
import os
from pathlib import Path

_NEP_DIR = Path(__file__).resolve().parent.parent / "NiftyEdgePortfolio"
_spec = importlib.util.spec_from_file_location("nep_config", _NEP_DIR / "config.py")
_nep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_nep)                 # also loads trading/.env into os.environ
globals().update({k: v for k, v in vars(_nep).items() if not k.startswith("__") and k[:1].isupper() or k in (
    "clientid", "apikey", "mpin", "token", "monitoring_enabled", "telegram_enabled", "telegram_bot_token", "telegram_chat_id")})
_env_flag = _nep._env_flag

# ============================ RUN MODE ============================
# Paper by default. Real orders ONLY with SEP_LIVE=true. NEP_LIVE does NOT switch SEP live (and vice versa).
ALGO_NAME = "SensexEdgePortfolio"   # must equal the name registered in the control centre
DRY_RUN = not _env_flag("SEP_LIVE", default="false")

# ============================ INSTRUMENT ============================
INDEX_NAME = "SENSEX"        # scrip-master "name" of the SENSEX options (BFO)
INDEX_TOKEN = "99919000"     # SENSEX index on BSE (Angel One) - verify in the scrip master before going live
INDEX_EXCH = "BSE"
OPT_EXCH = "BFO"
INDEX_WS_TYPE = 3            # SmartWebSocketV2 exchangeType: 3 = BSE cash/index
OPT_WS_TYPE = 4              # 4 = BSE F&O
STRIKE_STEP = 100
LOT_SIZE = 20                # SENSEX lot size - verify before live
FREEZE_QTY = 1000            # BSE SENSEX freeze quantity - verify before live
CHAIN_HALF_WIDTH = 5000
CHAIN_WS_RANGE = 5000        # pre-subscribe strikes ATM +/- this (nearest 2 expiries, ~400 tokens)
CHAIN_RECENTRE_POINTS = 1500
EXCH_TXN_RATE = 0.000325     # BSE options exchange transaction charge (NSE: 0.03503%)

# ============================ STRATEGIES ============================
# Rollout (6 Dec 2026): paper only, 1 lot of the Rs100 DTE1 strangle (P60-B).
# Go live after 12-15 good paper expiries; add the ATM straddle (P60-A, 1 lot per Rs4L) only after that.
# margin_per_lot = margin for ONE entry call (2 naked SENSEX short legs) - check the broker's figure.
STRATEGIES = {
    "strangle100_dte1": {"enabled": True,  "lots": 1, "tag": "SEP_S100", "margin_per_lot": 315000},
    "straddle_dte1":    {"enabled": False, "lots": 1, "tag": "SEP_STR",  "margin_per_lot": 315000},
}

# Minute index m: 0 = 09:15 candle ... 374 = 15:29 candle (as NEP).

# P60-B: day before SENSEX expiry, 13:15 - sell CE >= ATM and PE <= ATM with premium nearest Rs100.
STRANGLE100_DTE1 = {
    "select_minute": 239,         # 13:14 close: ATM = spot rounded to 100
    "entry_minute": 240,          # 13:15 close: pick strikes from the chain and sell both legs
    "target_premium": 100.0,
    "max_premium_diff_pct": 0.30, # skip the day if a leg's nearest premium is > 30% from Rs100
    "strike_width": 5000,         # search strikes ATM .. ATM +/- 5000 (backtest: within 6% of spot)
    "need_both_legs": True,
    "sl_mult": 1.5,               # SL per leg on 1-min closes, overnight included
    "disaster_mult": 2.25,        # intrabar safety stop + resting broker SL (protects overnight if the process dies)
    "exit_minute": 360,           # expiry day 15:15 close
}

# P60-A (disabled): same timing, ATM CE + ATM PE, SL 2x per leg. Enable only after B has held up live.
STRADDLE_DTE1 = {
    "select_minute": 239, "entry_minute": 240, "target_premium": None, "max_premium_diff_pct": None,
    "strike_width": 0, "need_both_legs": True, "sl_mult": 2.0, "disaster_mult": 3.0, "exit_minute": 360,
}

# ============================ RISK ============================
CAPITAL = 400_000
DAILY_LOSS_LIMIT = 25_000         # on the COMBINED day P&L of SEP + NEP (same account; see PEER_DAY_PNL_FILES)
DAILY_LOSS_ACTION = "BLOCK_NEW"
PORTFOLIO_DD_STOP = 16_000        # SEP drawdown from its equity peak (1.5x P60-B's backtest MDD) -> flatten + HALT
MANUAL_GUARD = dict(_nep.MANUAL_GUARD, auto_exit=False)   # only SENSEX options are judged (instruments are SENSEX-only)
HISTORY_BACKFILL_DAYS = 0         # no indicator strategies yet
HISTORY_BACKFILL_FUT_DAYS = 0

# ============================ FILES ============================
ALGO_DIR = Path(__file__).resolve().parent
NEP_DIR = _NEP_DIR
RUNTIME_DIR = ALGO_DIR / "runtime"       # git-ignored
STATE_FILE = RUNTIME_DIR / "state.json"
JOURNAL_FILE = RUNTIME_DIR / "journal.csv"
BARS_DIR = RUNTIME_DIR / "bars"
BARS_FUT_DIR = RUNTIME_DIR / "bars_fut"
HALT_FILE = RUNTIME_DIR / "HALTED"
LOG_DIR = ALGO_DIR / "logs"
DAY_PNL_FILE = RUNTIME_DIR / "day_pnl.json"
PEER_DAY_PNL_FILES = [NEP_DIR / "runtime" / "day_pnl.json"]
REPLAY_SPOT_FILE = "2021to2026_Sensex_Spot_ICICI.csv"

# ============================ SHARED RUNTIME STATE (SEP's own) ============================
objconn = None
sws = None
ltp = {}
orderbook = []
positions = []
kill_switch = False
