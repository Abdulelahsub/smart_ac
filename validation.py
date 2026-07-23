"""Central validation rules for editable process signals."""

from __future__ import annotations

from math import isfinite
from typing import Any

from function_blocks import DataType


SIGNAL_RANGES: dict[str, tuple[float, float]] = {
    "RETURN_AIR_TEMP": (-30.0, 80.0),
    "SUPPLY_AIR_TEMP": (-30.0, 80.0),
    "SUCTION_PRESSURE": (10.0, 600.0),
    "DISCHARGE_PRESSURE": (10.0, 700.0),
    "SUCTION_TEMP": (-40.0, 80.0),
    "ROOM_TEMP": (-10.0, 60.0),
    "HUMIDITY": (0.0, 100.0),
    "CURRENT": (0.0, 200.0),
    "MAX_CURRENT_LIMIT": (0.1, 200.0),
    "VOLTAGE": (0.0, 500.0),
    "POWER_FACTOR": (0.0, 1.0),
    "FAN_POWER": (0.0, 5000.0),
    "MONTHLY_BASE_KWH": (0.0, 1_000_000.0),
    "CUSTOM_TARIFF_RATE": (0.0, 1000.0),
    "TARGET_SH": (0.0, 40.0),
    "LOW_PRESSURE_TRIP_LIMIT": (10.0, 600.0),
    "HIGH_PRESSURE_TRIP_LIMIT": (100.0, 700.0),
    "HIGH_DISCHARGE_TEMP_TRIP_LIMIT": (40.0, 160.0),
    "ANTI_FREEZE_TRIP_LIMIT": (-10.0, 20.0),
    "REFRIG_LEVEL_SENSITIVITY": (0.0, 50.0),
}


def parse_typed_value(text: str, data_type: DataType) -> Any:
    raw = str(text).strip()
    if data_type == DataType.BOOL:
        normalized = raw.lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        raise ValueError("Boolean value must be true/false, yes/no, on/off, or 1/0")
    if data_type == DataType.TEXT:
        return str(text)
    if not raw:
        raise ValueError("A numeric value is required")
    value = float(raw)
    if not isfinite(value):
        raise ValueError("Numeric value must be finite")
    return value


def validate_signal_value(name: str, value: Any) -> Any:
    if name not in SIGNAL_RANGES:
        return value
    number = float(value)
    low, high = SIGNAL_RANGES[name]
    if not low <= number <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return value
