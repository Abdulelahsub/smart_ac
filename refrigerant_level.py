"""Diagnostic refrigerant-level estimate derived from superheat deviation.

This is an engineering indication, not a direct measurement of refrigerant mass.
The estimate is only meaningful after the compressor and air flow are stable.
"""

from __future__ import annotations

from math import isfinite


def estimate_level_percent(
    superheat_deviation_c: float,
    sensitivity_pct_per_c: float = 5.0,
    minimum_pct: float = 0.0,
    maximum_pct: float = 120.0,
) -> float:
    """
    Estimate refrigerant level from:

        deviation = actual superheat - target superheat
        estimated level = 100 - deviation × sensitivity

    Positive deviation lowers the estimate; negative deviation raises it.
    """
    deviation = float(superheat_deviation_c)
    sensitivity = max(0.0, float(sensitivity_pct_per_c))

    if not isfinite(deviation):
        return float("nan")

    estimate = 100.0 - deviation * sensitivity
    return max(float(minimum_pct), min(float(maximum_pct), estimate))


def classify_level(
    estimated_level_pct: float,
    valid: bool = True,
) -> str:
    """Return a diagnostic status label for the estimated level."""
    if not valid or not isfinite(float(estimated_level_pct)):
        return "NOT VALID"

    level = float(estimated_level_pct)

    if level > 110.0:
        return "POSSIBLE OVERCHARGE"
    if level >= 90.0:
        return "NORMAL"
    if level >= 75.0:
        return "SLIGHTLY LOW"
    if level >= 50.0:
        return "LOW"
    return "VERY LOW"
