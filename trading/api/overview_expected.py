"""
Backtest expectation per strategy, in rupees per calendar month at the configured lots, for the TCC
Overview's "vs expected" column. Keyed by the algo's registered name, then the strategy name.

Source: NIFTY_DTE_EDGE_RESEARCH/results/NEP_SEP_DEC2026/combo_all_history.csv (NEP 2019-01 -> 2026-12,
SEP 2023-08 -> 2026-12, after charges, current lots) and P122 (ema_rocket, roll at 10 days, 1 lot).
Update when lots change or a strategy is added. A strategy missing here shows "—".
"""

EXPECTED_MONTHLY: dict[str, dict[str, float]] = {
    "NiftyEdgePortfolio": {
        "stbt": 12709,
        "st10": 8781,
        "btst9": 5649,
        "nifty_btst_option_buy": 5077,
        "upsurge_ce": 4782,
        "ema_rocket": 4692,
        "straddle0920": 2561,
        "otm4_1day": 1821,
        "strangle60": 1772,
        "delta12_dte2": 1690,
        "upsurge_pe": 1201,
    },
    "SensexEdgePortfolio": {
        "expiry_adjust": 6239,
        "btst150": 4057,
        "strangle100_dte1": 2920,
        "late_straddle": 2504,
    },
}
