"""Submission-local constants; no Torch/NumPy dependency."""
import math

BOARD = 28; PLANES = 40; SCALARS = 38
INTENTS = ("bank", "build", "upgrade", "remove", "attack", "mixed")
STATIONARY_OPS = ("wall", "turret", "support", "upgrade", "remove")
MOBILE_UNITS = ("PI", "EI", "SI")
BUDGET_BINS = (0.0, 0.25, 0.5, 0.75, 1.0)
# These categorical packet-size labels have exact replay support.  A replay
# packet by itself cannot prove ``max_affordable`` (that requires ordered
# residual MP accounting), so that unsupported fifth class is intentionally
# absent from both the artifact ABI and the live decoder.
COUNT_BINS = ("one", "two", "three_to_five", "six_to_ten")
EXPERTS = ("opening", "fortress_repair", "lane_pressure", "resource_bank")
ADVISORY_PROPOSALS = ("bank", "build", "upgrade", "remove", "attack")
PORTABLE_FORMAT = "terminal.spatial_true.portable.v1"


class ContractError(ValueError): pass


def finite(value, label):
    try: result = float(value)
    except (TypeError, ValueError, OverflowError) as exc: raise ContractError(label + " is not numeric") from exc
    if not math.isfinite(result): raise ContractError(label + " is not finite")
    return result


def in_bounds(x, y):
    if not (0 <= x < BOARD and 0 <= y < BOARD): return False
    width = y + 1 if y < 14 else BOARD - y
    return 14 - width <= x <= 14 + width - 1


def own_spawn(x, y): return in_bounds(x, y) and y < 14 and x in (13 - y, 14 + y)


def mobile_count_for_bin(index, affordable):
    """Return a legal count whose categorical meaning matches training.

    For range labels we deterministically choose the largest count inside the
    represented range that remains affordable.  Counts beyond ten have no
    advertised categorical class and are never invented by the decoder.
    """
    affordable = max(0, int(affordable))
    if affordable < 1 or not (0 <= int(index) < len(COUNT_BINS)):
        return 0
    label = COUNT_BINS[int(index)]
    if label == "one": return 1
    if label == "two": return 2 if affordable >= 2 else 0
    if label == "three_to_five": return min(5, affordable) if affordable >= 3 else 0
    if label == "six_to_ten": return min(10, affordable) if affordable >= 6 else 0
    return 0


def legal_mobile_count_bins(affordable):
    """Classes that can be realized without changing their label meaning."""
    return [index for index in range(len(COUNT_BINS))
            if mobile_count_for_bin(index, affordable) > 0]
