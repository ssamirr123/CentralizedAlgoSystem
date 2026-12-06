"""Re-export NiftyEdgePortfolio's Strategy base class (single source; SEP adds no behaviour)."""
import importlib.util
import sys
from pathlib import Path

_p = Path(__file__).resolve().parents[2] / "NiftyEdgePortfolio" / "strategies" / "base.py"
if "nep_strategy_base" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("nep_strategy_base", _p)
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules["nep_strategy_base"] = _mod
    _spec.loader.exec_module(_mod)
Strategy = sys.modules["nep_strategy_base"].Strategy
