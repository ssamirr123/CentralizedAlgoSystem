"""SEP strategy plug-ins. Register here; the name must match config.STRATEGIES."""
from strategies.dte1_short import Strangle100Dte1, StraddleDte1

REGISTRY = {
    "strangle100_dte1": Strangle100Dte1,
    "straddle_dte1": StraddleDte1,
}
