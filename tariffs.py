"""Saudi Arabia and Bahrain electricity tariff calculations."""

from __future__ import annotations

from typing import Optional


TARIFF_PROFILES = (
    "Saudi Residential",
    "Bahrain Bahraini Single Account",
    "Bahrain Non-Bahraini / Multiple Accounts",
    "Bahrain Commercial",
    "Custom Flat Rate",
    "Custom SAR Flat Rate",
    "Custom BHD Flat Rate",
    "Custom AED Flat Rate",
    "Custom USD Flat Rate",
    "Custom EUR Flat Rate",
)


def progressive_cost(
    total_kwh: float,
    tiers: tuple[tuple[Optional[float], float], ...],
) -> float:
    remaining = max(0.0, float(total_kwh))
    previous_limit = 0.0
    total_cost = 0.0

    for upper_limit, rate in tiers:
        if upper_limit is None:
            total_cost += remaining * rate
            break

        tier_width = max(0.0, upper_limit - previous_limit)
        used = min(remaining, tier_width)
        total_cost += used * rate
        remaining -= used
        previous_limit = upper_limit

        if remaining <= 0:
            break

    return total_cost


def tariff_increment_cost(
    profile: str,
    base_kwh: float,
    ac_kwh: float,
    custom_rate: float,
) -> tuple[float, str]:
    """Calculate only the extra bill caused by the AC energy."""
    base = max(0.0, float(base_kwh))
    energy = max(0.0, float(ac_kwh))
    profile = str(profile)

    if profile == "Saudi Residential":
        tiers = ((6000.0, 0.18), (None, 0.30))
        currency = "SAR"

    elif profile == "Bahrain Bahraini Single Account":
        tiers = (
            (3000.0, 0.003),
            (5000.0, 0.009),
            (7000.0, 0.016),
            (None, 0.032),
        )
        currency = "BHD"

    elif profile == "Bahrain Non-Bahraini / Multiple Accounts":
        tiers = ((None, 0.032),)
        currency = "BHD"

    elif profile == "Bahrain Commercial":
        tiers = ((5000.0, 0.022), (None, 0.032))
        currency = "BHD"

    elif profile.startswith("Custom ") and profile.endswith(" Flat Rate"):
        tiers = ((None, max(0.0, float(custom_rate))),)
        requested_currency = profile.removeprefix("Custom ").removesuffix(
            " Flat Rate",
        )
        currency = (
            requested_currency
            if requested_currency in {"SAR", "BHD", "AED", "USD", "EUR"}
            else "CUSTOM"
        )

    else:
        tiers = ((None, max(0.0, float(custom_rate))),)
        currency = "CUSTOM"

    before = progressive_cost(base, tiers)
    after = progressive_cost(base + energy, tiers)
    return max(0.0, after - before), currency
