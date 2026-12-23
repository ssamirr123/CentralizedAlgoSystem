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
    # P64 (9 Dec 2026): paper only. Narrow research fail (t 1.83 on 3.3 years) - paper-trade ~3 months first.
    # margin_per_lot = premium for one side (~Rs150 x 1.5 x 20 = Rs4.5k) with room; CE and PE can both be held.
    "btst150":          {"enabled": True,  "lots": 1, "tag": "SEP_BT150", "margin_per_lot": 10000},
    # P105 (23 Dec 2026): paper first. Expiry-day ATM straddle with re-entries/adjustments (Arun's blog).
    # At most 2 naked legs open at once; margin_per_lot is per LEG (entry asks for 2x, each re-entry 1x).
    "expiry_adjust":    {"enabled": True,  "lots": 1, "tag": "SEP_EXADJ", "margin_per_lot": 160000},
    # P104 (23 Dec 2026): paper only. Expiry-day 12:00 ATM straddle; passes research, ~uncorrelated with NEP/SEP.
    # Paper 3-6 months (judge on the Thursday-expiry era) before SEP_LIVE. margin_per_lot = one naked SENSEX straddle.
    "late_straddle":    {"enabled": True,  "lots": 1, "tag": "SEP_LS12", "margin_per_lot": 280000},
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

# P64: overnight option BUYING (Sanket's BTST rules, Rs150 premium). Every session; nearest weekly
# expiry, the next one on expiry day. Decided on 1-min closes (backtest: first touch) - see the plug-in docstring.
BTST150 = {
    "select_minute": 5,           # 09:20 close: pick CE and PE nearest Rs150
    "target_premium": 150.0,
    "min_premium": 120.0,         # arm a side only if its nearest premium is within Rs120-180
    "max_premium": 180.0,
    "strike_width": 5000,         # search OTM side ATM .. ATM +/- 5000
    "itm_width": 1000,            # and up to 1000 points the other side of ATM
    "trigger_mult": 1.5,          # buy when a 1-min close >= 1.5 x the 09:20 premium (once per side per day)
    "last_entry_minute": 370,     # 15:25 close (backtest 15:29) so the market order fills before the close
    "sl_mult": 0.5,               # stop: 1-min close <= 0.5 x entry, overnight included
    "disaster_mult": 0.35,        # intrabar safety stop + resting broker SELL SL (protects overnight if the process dies)
    "exit_minute": 9,             # next session 09:24 close (= 09:25 open)
}

# P105: SENSEX EXPIRY day, 09:22 ATM straddle; core legs target 0.5x / stop 1.6x, target -> new ATM leg same side,
# stop -> opposite-side leg priced nearest Rs100 (stop 1.5x, no target), chains; no new legs after 15:00; exit 15:15.
EXPIRY_ADJUST = {
    "entry_minute": 7,            # 09:22 close
    "core_target_mult": 0.5,
    "core_sl_mult": 1.6,          # on 1-min closes
    "core_disaster_mult": 2.4,    # intrabar safety stop + resting broker SL (live)
    "adj_premium": 100.0,
    "adj_sl_mult": 1.5,
    "adj_disaster_mult": 2.25,
    "strike_width": 3000,         # search ATM +/- 3000 for the ~Rs100 adjustment strike
    "last_new_minute": 345,       # 15:00 close: no new legs after this
    "exit_minute": 360,           # 15:15 close
}

# P104: SENSEX expiry day, 12:00 sell ATM CE + ATM PE, SL 80% per leg on 1-min closes, other leg to cost after
# the first stop, exit 15:20. Intraday only.
LATE_STRADDLE = {
    "entry_minute": 165,          # 12:00 close: ATM = spot rounded to 100, sell CE + PE
    "exit_minute": 365,           # 15:20 close: time exit
    "min_premium": 1.0,
    "sl_mult": 1.8,               # SL when a 1-min close >= 1.8 x entry (80%)
    "move_to_cost": True,         # after one leg stops, the other's SL = its entry price
    "disaster_mult": 2.6,         # intrabar safety stop (live only) + resting broker SL
}

# ============================ RISK ============================
CAPITAL = 400_000
DAILY_LOSS_LIMIT = 25_000         # on the COMBINED day P&L of SEP + NEP (same account; see PEER_DAY_PNL_FILES)
DAILY_LOSS_ACTION = "BLOCK_NEW"
PORTFOLIO_DD_STOP = 127_000       # SEP drawdown from its equity peak -> flatten + HALT. 1.5 x (P60-B MDD 10.8k + P64 BTST MDD 36.4k + P105 MDD 22.2k + P104 MDD 15.5k)
                                  # (was 70k before expiry_adjust was added, 23 Dec 2026)
                                  # (was 16k with the strangle alone; BTST150's normal losing runs would have tripped it)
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
