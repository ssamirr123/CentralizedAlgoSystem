"""SEP strategy plug-ins. Register here; the name must match config.STRATEGIES."""
from strategies.btst150 import Btst150
from strategies.dte1_short import Strangle100Dte1, StraddleDte1
from strategies.late_straddle import LateStraddle
from strategies.expiry_adjust import ExpiryAdjust

REGISTRY = {
    "strangle100_dte1": Strangle100Dte1,
    "straddle_dte1": StraddleDte1,
    "btst150": Btst150,
    "late_straddle": LateStraddle,
    "expiry_adjust": ExpiryAdjust,
}
