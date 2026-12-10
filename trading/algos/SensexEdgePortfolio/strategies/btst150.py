"""
SENSEX overnight (BTST) option buying, Rs150 premium (research: NIFTY_DTE_EDGE_RESEARCH REGISTRY P64).
The logic lives in NiftyEdgePortfolio/strategies/btst_option_buy.py (shared with NEP's nifty_btst_option_buy);
SEP's config.BTST150 supplies the SENSEX numbers (Rs150, band Rs120-180, strike step 100).
"""
import importlib.util
import sys
from pathlib import Path

_p = Path(__file__).resolve().parents[2] / "NiftyEdgePortfolio" / "strategies" / "btst_option_buy.py"
if "nep_btst_option_buy" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("nep_btst_option_buy", _p)
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules["nep_btst_option_buy"] = _mod
    _spec.loader.exec_module(_mod)


class Btst150(sys.modules["nep_btst_option_buy"].BtstOptionBuy):
    name = "btst150"
