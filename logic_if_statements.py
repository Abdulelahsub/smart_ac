"""Executable IF/ELIF reference for the complete Smart AC FBD program.

This module is the reviewed textual equivalent of the built-in program in
``logic_model.py``.  Every calculation and control decision is labelled with
the corresponding FBD block ID.  INPUT and OUTPUT blocks only expose tags, and
FLAG blocks only copy a tag, so their routing is documented by
``FLAG_SOURCE_MAP`` at the end of each scan.

Scan order intentionally matches the graphical runtime:

1. fixed-speed split-AC plant/sensor simulation;
2. calculations, energy accumulator and tariff;
3. alarms and filter-baseline capture;
4. safety trips and the latched manual-restart interlock;
5. permissive-to-start and operating-mode selection.

The program is stateful because TON timers, SR latches, accumulated energy and
compressor minimum-on/minimum-off timing must survive between scans.
"""

from __future__ import annotations

from math import atan, isfinite, sqrt
from typing import Any, Mapping

try:  # Support both package imports and direct execution from this folder.
    from .r410a_pt import saturation_temp_r410a_psig
    from .refrigerant_level import classify_level, estimate_level_percent
    from .tariffs import tariff_increment_cost
except ImportError:  # pragma: no cover - direct-file use
    from r410a_pt import saturation_temp_r410a_psig
    from refrigerant_level import classify_level, estimate_level_percent
    from tariffs import tariff_increment_cost


DEFAULT_TAGS: dict[str, Any] = {
    # Analog/text inputs and settings.
    "RETURN_AIR_TEMP": 26.0,
    "SUPPLY_AIR_TEMP": 16.0,
    "SUCTION_PRESSURE": 120.7,
    "DISCHARGE_PRESSURE": 340.0,
    "SUCTION_TEMP": 12.0,
    "ROOM_TEMP": 27.0,
    "HUMIDITY": 55.0,
    "CURRENT": 8.0,
    "MAX_CURRENT_LIMIT": 15.0,
    "VOLTAGE": 230.0,
    "POWER_FACTOR": 0.95,
    "TARIFF_PROFILE": "Saudi Residential",
    "MONTHLY_BASE_KWH": 0.0,
    "CUSTOM_TARIFF_RATE": 0.18,
    "TARGET_SH": 7.0,
    "LOW_PRESSURE_TRIP_LIMIT": 80.0,
    "HIGH_PRESSURE_TRIP_LIMIT": 500.0,
    "HIGH_DISCHARGE_TEMP_TRIP_LIMIT": 105.0,
    "ANTI_FREEZE_TRIP_LIMIT": 5.0,
    "REFRIG_LEVEL_SENSITIVITY": 5.0,
    "FAN_POWER": 90.0,
    "BASELINE_FAN_POWER": 90.0,
    "BASELINE_FAN_POWER_LOW": 40.0,
    "BASELINE_FAN_POWER_MEDIUM": 65.0,
    "BASELINE_FAN_POWER_HIGH": 90.0,
    "FILTER_LIFE_REFERENCE_W": 90.0,
    "BASELINE_DELTA_T": 10.0,
    "BASELINE_TOTAL_POWER_W": 1748.0,
    "NORMAL_SETPOINT": 22.0,
    "NORMAL_FAN": "AUTO",
    "NORMAL_MODE": "COOLING",
    "OUTDOOR_TEMP": 35.0,
    "DISCHARGE_TEMP": 37.0,
    "THERMOSTAT_DIFFERENTIAL": 0.5,
    "COMPRESSOR_MIN_ON_S": 120.0,
    "COMPRESSOR_MIN_OFF_S": 180.0,

    # Boolean field inputs and operator commands.
    "HVAC_RUNNING": True,
    "COMPRESSOR_RUNNING": True,
    "FAN_MAX": True,
    "PRESENCE": True,
    "LOCATION_AWAY": False,
    "LOCATION_IN_ZONE": False,
    "LOCATION_HOME": True,
    "DOOR_OPEN": False,
    "WINDOW_OPEN": False,
    "NO_FATAL": True,
    "SMART_MODE": True,
    "LOGIC_BYPASS": False,
    "AC_RUN_COMMAND": False,
    "DRAIN_LEVEL_HIGH": False,
    "ALARM_RESET": False,
    "FILTER_RESET": False,
    "SAFETY_RESET": False,
    "SIM_LOW_PRESSURE_FAULT": False,
    "SIM_OVERCURRENT_FAULT": False,
    "SIM_HIGH_PRESSURE_FAULT": False,
    "SIM_HIGH_DISCHARGE_TEMP_FAULT": False,
    "SIM_ANTI_FREEZE_FAULT": False,
    "SIM_SENSOR_FAULT": False,

    # Calculated values, alarm/trip states and final commands.
    "DELTA_T": 0.0,
    "KW": 0.0,
    "KWH": 0.0,
    "COST": 0.0,
    "CURRENCY": "SAR",
    "SAT_TEMP": 0.0,
    "SUPERHEAT": 0.0,
    "SH_DEVIATION": 0.0,
    "WET_BULB": 0.0,
    "REFRIG_LEVEL_EST_PCT": 0.0,
    "REFRIG_LEVEL_STATUS": "NOT VALID",
    "SAT_TEMP_VALID": True,
    "REFRIG_ESTIMATE_VALID": False,
    "TOTAL_POWER_W": 0.0,
    "FAN_POWER_DIFF_W": 0.0,
    "FAN_POWER_CHANGE_PCT": 0.0,
    "TOTAL_POWER_DIFF_W": 0.0,
    "TOTAL_POWER_CHANGE_PCT": 0.0,
    "FAN_CURRENT": 0.0,
    "FILTER_LIFE_PCT": 100.0,
    "AC_STATUS_LED": "OFF",
    "DELTA_T_DIFF_C": 0.0,
    "DELTA_T_CHANGE_PCT": 0.0,
    "LOW_DELTA_T": False,
    "HIGH_SUPERHEAT": False,
    "LOW_SUCTION_PRESSURE": False,
    "LOW_REFRIG_COND": False,
    "LOW_REFRIG_ALARM": False,
    "DOOR_WINDOW_OPEN": False,
    "DOOR_ALARM_COND": False,
    "DOOR_WINDOW_ALARM": False,
    "DRAIN_ALARM": False,
    "FILTER_ALARM_COND": False,
    "FILTER_CAPTURE_ALLOWED": False,
    "FILTER_CAPTURE_REJECTED": False,
    "FILTER_BASELINE_VALID": True,
    "CLEAN_FILTER_ALARM": False,
    "MASTER_ALARM": False,
    "FATAL_TRIP": False,
    "LOW_PRESSURE_TRIP": False,
    "OVERCURRENT_TRIP": False,
    "HIGH_PRESSURE_TRIP": False,
    "HIGH_DISCHARGE_TEMP_TRIP": False,
    "ANTI_FREEZE_TRIP": False,
    "SENSOR_FAULT_CONDITION": False,
    "SENSOR_FAULT_ALARM": False,
    "SAFETY_TRIP_CONDITION": False,
    "SAFETY_TRIP_LATCHED": False,
    "PERMISSIVE_TO_START": False,
    "RESTART_REQUIRED": False,
    "SMART_CONTROL_ACTIVE": False,
    "WATER_TRIP": False,
    "EMPTY_ROOM": False,
    "HIGH_HUMIDITY": False,
    "ACTIVE_MODE": "NORMAL_OPERATION",
    "FINAL_SP": 22.0,
    "FINAL_FAN": "AUTO",
    "FINAL_MODE": "COOLING",
    "HVAC_ENABLE_CMD": False,
    "COOLING_DEMAND": False,
    "COMPRESSOR_LOCKOUT": False,
    "COMPRESSOR_RUNTIME_S": 120.0,
    "COMPRESSOR_OFFTIME_S": 0.0,
    "ACTUAL_FAN_SPEED": "OFF",

    # Named internal wires from the FBD.
    "_VA": 0.0,
    "_PRESSURE_TRIP_MARGIN": 0.0,
    "_CURRENT_TRIP_MARGIN": 0.0,
    "_HIGH_PRESSURE_MARGIN": 0.0,
    "_HIGH_PRESSURE_RAW": False,
    "_HIGH_PRESSURE_COND": False,
    "_DISCH_TEMP_MARGIN": 0.0,
    "_HIGH_DISCH_TEMP_RAW": False,
    "_HIGH_DISCH_TEMP_COND": False,
    "_ANTI_FREEZE_MARGIN": 0.0,
    "_ANTI_FREEZE_RAW": False,
    "_ANTI_FREEZE_COND": False,
    "_LR_TIMER": False,
    "_F_TIMER": False,
    "_NOT_BYPASS": False,
    "_NOT_PRESENCE": False,
    "_EMPTY_COND": False,
    "_TRIP_CONDITION_CLEAR": False,
}


# All 80 visible FLAG blocks.  A FLAG is a separately addressable alias; it
# does not alter or calculate the value of its canonical source tag.
FLAG_SOURCE_MAP: dict[str, str] = {
    "FLAG_MODE_WATER_TRIP_SELECT": "WATER_TRIP",
    "REF_ALM_CLEAN_FILTER_ALARM_17": "CLEAN_FILTER_ALARM",
    "REF_ALM_COMPRESSOR_RUNNING_04": "COMPRESSOR_RUNNING",
    "REF_ALM_DOOR_WINDOW_ALARM_15": "DOOR_WINDOW_ALARM",
    "REF_ALM_DRAIN_ALARM_16": "DRAIN_ALARM",
    "REF_ALM_FAN_MAX_07": "FAN_MAX",
    "REF_ALM_FILTER_CAPTURE_ALLOWED_09": "FILTER_CAPTURE_ALLOWED",
    "REF_ALM_FILTER_CAPTURE_ALLOWED_10": "FILTER_CAPTURE_ALLOWED",
    "REF_ALM_FILTER_CAPTURE_ALLOWED_11": "FILTER_CAPTURE_ALLOWED",
    "REF_ALM_FILTER_CAPTURE_ALLOWED_13": "FILTER_CAPTURE_ALLOWED",
    "REF_ALM_FILTER_RESET_06": "FILTER_RESET",
    "REF_ALM_HVAC_RUNNING_05": "HVAC_RUNNING",
    "REF_ALM_LOW_REFRIG_ALARM_12": "LOW_REFRIG_ALARM",
    "REF_ALM_LOW_REFRIG_ALARM_14": "LOW_REFRIG_ALARM",
    "REF_ALM_REF_LOCAL_ALM_DELTA_T_01": "REF_LOCAL_ALM_DELTA_T",
    "REF_ALM_REF_LOCAL_ALM_DELTA_T_02": "REF_LOCAL_ALM_DELTA_T",
    "REF_ALM_REF_LOCAL_ALM_FAN_POWER_08": "REF_LOCAL_ALM_FAN_POWER",
    "REF_ALM_REF_LOCAL_ALM_SUCTION_PRESSURE_03": "REF_LOCAL_ALM_SUCTION_PRESSURE",
    "REF_ALM_SENSOR_FAULT_ALARM_18": "SENSOR_FAULT_ALARM",
    "REF_CALC_BASELINE_DELTA_T_16": "BASELINE_DELTA_T",
    "REF_CALC_BASELINE_FAN_POWER_11": "BASELINE_FAN_POWER",
    "REF_CALC_BASELINE_TOTAL_POWER_W_13": "BASELINE_TOTAL_POWER_W",
    "REF_CALC_DELTA_T_15": "DELTA_T",
    "REF_CALC_DELTA_T_17": "DELTA_T",
    "REF_CALC_FAN_POWER_10": "FAN_POWER",
    "REF_CALC_REFRIG_ESTIMATE_VALID_07": "REFRIG_ESTIMATE_VALID",
    "REF_CALC_REFRIG_ESTIMATE_VALID_09": "REFRIG_ESTIMATE_VALID",
    "REF_CALC_REFRIG_LEVEL_EST_PCT_08": "REFRIG_LEVEL_EST_PCT",
    "REF_CALC_REF_LOCAL_CALC_KWH_18": "REF_LOCAL_CALC_KWH",
    "REF_CALC_SAT_TEMP_03": "SAT_TEMP",
    "REF_CALC_SAT_TEMP_VALID_05": "SAT_TEMP_VALID",
    "REF_CALC_SH_DEVIATION_06": "SH_DEVIATION",
    "REF_CALC_SUCTION_PRESSURE_02": "SUCTION_PRESSURE",
    "REF_CALC_SUPERHEAT_04": "SUPERHEAT",
    "REF_CALC_TOTAL_POWER_W_01": "TOTAL_POWER_W",
    "REF_CALC_TOTAL_POWER_W_12": "TOTAL_POWER_W",
    "REF_CALC_TOTAL_POWER_W_14": "TOTAL_POWER_W",
    "REF_LOCAL_ALM_CURRENT": "CURRENT",
    "REF_LOCAL_ALM_DELTA_T": "DELTA_T",
    "REF_LOCAL_ALM_DELTA_T_CHANGE_PCT": "DELTA_T_CHANGE_PCT",
    "REF_LOCAL_ALM_DISCHARGE_PRESSURE": "DISCHARGE_PRESSURE",
    "REF_LOCAL_ALM_DISCHARGE_TEMP": "DISCHARGE_TEMP",
    "REF_LOCAL_ALM_FAN_POWER": "FAN_POWER",
    "REF_LOCAL_ALM_FAN_POWER_CHANGE_PCT": "FAN_POWER_CHANGE_PCT",
    "REF_LOCAL_ALM_HUMIDITY": "HUMIDITY",
    "REF_LOCAL_ALM_RETURN_AIR_TEMP": "RETURN_AIR_TEMP",
    "REF_LOCAL_ALM_SUCTION_PRESSURE": "SUCTION_PRESSURE",
    "REF_LOCAL_ALM_SUCTION_TEMP": "SUCTION_TEMP",
    "REF_LOCAL_ALM_SUPERHEAT": "SUPERHEAT",
    "REF_LOCAL_ALM_SUPPLY_AIR_TEMP": "SUPPLY_AIR_TEMP",
    "REF_LOCAL_ALM_TOTAL_POWER_CHANGE_PCT": "TOTAL_POWER_CHANGE_PCT",
    "REF_LOCAL_ALM_VOLTAGE": "VOLTAGE",
    "REF_LOCAL_CALC_COMPRESSOR_RUNNING": "COMPRESSOR_RUNNING",
    "REF_LOCAL_CALC_KWH": "KWH",
    "REF_LOCAL_MODE_DOOR_WINDOW_OPEN": "DOOR_WINDOW_OPEN",
    "REF_LOCAL_MODE_DRAIN_ALARM": "DRAIN_ALARM",
    "REF_LOCAL_MODE_DRAIN_LEVEL_HIGH": "DRAIN_LEVEL_HIGH",
    "REF_LOCAL_MODE_HUMIDITY": "HUMIDITY",
    "REF_LOCAL_MODE_HVAC_RUNNING": "HVAC_RUNNING",
    "REF_LOCAL_PAGE_COMPRESSOR_RUNNING": "COMPRESSOR_RUNNING",
    "REF_LOCAL_PAGE_SENSOR_FAULT_ALARM": "SENSOR_FAULT_ALARM",
    "REF_MODE_ACTIVE_MODE_04": "ACTIVE_MODE",
    "REF_MODE_ACTIVE_MODE_05": "ACTIVE_MODE",
    "REF_MODE_ACTIVE_MODE_06": "ACTIVE_MODE",
    "REF_MODE_ACTIVE_MODE_07": "ACTIVE_MODE",
    "REF_MODE_LOGIC_BYPASS_01": "LOGIC_BYPASS",
    "REF_MODE_PRESENCE_02": "PRESENCE",
    "REF_MODE_SMART_CONTROL_ACTIVE_03": "SMART_CONTROL_ACTIVE",
    "REF_PAGE_ANTI_FREEZE_TRIP_09": "ANTI_FREEZE_TRIP",
    "REF_PAGE_DRAIN_LEVEL_HIGH_04": "DRAIN_LEVEL_HIGH",
    "REF_PAGE_FATAL_TRIP_03": "FATAL_TRIP",
    "REF_PAGE_HIGH_DISCHARGE_TEMP_TRIP_08": "HIGH_DISCHARGE_TEMP_TRIP",
    "REF_PAGE_HIGH_PRESSURE_TRIP_07": "HIGH_PRESSURE_TRIP",
    "REF_PAGE_LOW_PRESSURE_TRIP_05": "LOW_PRESSURE_TRIP",
    "REF_PAGE_OVERCURRENT_TRIP_06": "OVERCURRENT_TRIP",
    "REF_PAGE_REF_LOCAL_PAGE_COMPRESSOR_RUNNING_01": "REF_LOCAL_PAGE_COMPRESSOR_RUNNING",
    "REF_PAGE_REF_LOCAL_PAGE_COMPRESSOR_RUNNING_02": "REF_LOCAL_PAGE_COMPRESSOR_RUNNING",
    "REF_PAGE_REF_LOCAL_PAGE_SENSOR_FAULT_ALARM_10": "REF_LOCAL_PAGE_SENSOR_FAULT_ALARM",
    "REF_PAGE_SAFETY_TRIP_CONDITION_11": "SAFETY_TRIP_CONDITION",
    "REF_PAGE_SAFETY_TRIP_LATCHED_01": "SAFETY_TRIP_LATCHED",
    "REF_STATUS_FILTER_FAN_POWER": "FAN_POWER",
}


class SmartACIFProgram:
    """Stateful, directly executable IF-statement version of the FBD."""

    def __init__(self, initial_tags: Mapping[str, Any] | None = None) -> None:
        self.tags = dict(DEFAULT_TAGS)
        if initial_tags is not None:
            self.tags.update(initial_tags)

        self.energy_kwh = self._real("KWH", 0.0)
        self._timer_elapsed_s = {
            "B_LR_TON": 0.0,
            "B_DW_TON": 0.0,
            "B_DR_TON": 0.0,
            "B_F_TON": 0.0,
            "B_EMPTY_TON": 0.0,
            "B_HIGH_PRESSURE_TON": 0.0,
            "B_HIGH_DISCH_TEMP_TON": 0.0,
            "B_ANTI_FREEZE_TON": 0.0,
            "B_SENSOR_FAULT_TON": 0.0,
        }
        self._latches = {
            "B_LR_SR": bool(self.tags["LOW_REFRIG_ALARM"]),
            "B_F_SR": bool(self.tags["CLEAN_FILTER_ALARM"]),
            "B_SAFETY_TRIP_LATCH": bool(self.tags["SAFETY_TRIP_LATCHED"]),
        }
        self._filter_reset_previous = bool(self.tags["FILTER_RESET"])
        self._compressor_on_elapsed_s = self._real("COMPRESSOR_RUNTIME_S", 120.0)
        # Match the FBD runtime's initial anti-short-cycle state.
        self._compressor_off_elapsed_s = 180.0
        self._low_pressure_trip_elapsed_s = 0.0
        self._overcurrent_trip_elapsed_s = 0.0
        self._refresh_flags()

    def set_inputs(self, values: Mapping[str, Any]) -> None:
        """Apply field or operator inputs before the next scan."""
        self.tags.update(values)

    def scan(
        self,
        dt_s: float,
        inputs: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute one complete scan and return a snapshot of all tags."""
        if inputs is not None:
            self.set_inputs(inputs)

        dt_s = max(0.0, float(dt_s))
        t = self.tags

        self._simulate_split_ac(dt_s)
        self._calculations(dt_s)
        self._alarms(dt_s)
        self._trips(dt_s)
        self._permissive()
        self._modes(dt_s)
        self._unit_status()
        self._refresh_flags()
        return dict(t)

    def _real(self, name: str, default: float) -> float:
        try:
            value = float(self.tags[name])
            if isfinite(value):
                return value
        except (KeyError, TypeError, ValueError):
            pass
        return float(default)

    @staticmethod
    def _percent_change(current: float, baseline: float) -> float:
        # B_FAN_PCT / B_TOTAL_PCT / B_DT_PCT
        if abs(baseline) > 1e-9:
            return (current - baseline) / abs(baseline) * 100.0
        return 0.0

    def _ton(self, block_id: str, condition: bool, preset_s: float, dt_s: float) -> bool:
        """IEC-style non-retentive on-delay timer written with IF logic."""
        if condition:
            elapsed = self._timer_elapsed_s[block_id] + dt_s
            if elapsed > preset_s:
                elapsed = preset_s
            self._timer_elapsed_s[block_id] = elapsed
        else:
            self._timer_elapsed_s[block_id] = 0.0

        if self._timer_elapsed_s[block_id] >= preset_s:
            return True
        return False

    def _sr(self, block_id: str, set_input: bool, reset_input: bool) -> bool:
        """Set-dominant SR latch, matching ``LatchState.update``."""
        if reset_input:
            self._latches[block_id] = False
        if set_input:
            self._latches[block_id] = True
        return self._latches[block_id]

    def _simulate_split_ac(self, dt_s: float) -> None:
        """Fixed-speed split AC with thermostat hysteresis and anti-short-cycle."""
        t = self.tags
        enabled = bool(t["HVAC_ENABLE_CMD"])
        mode = str(t["FINAL_MODE"]).upper()
        room = self._real("ROOM_TEMP", 27.0)
        setpoint = self._real("FINAL_SP", self._real("NORMAL_SETPOINT", 22.0))
        differential = max(0.1, self._real("THERMOSTAT_DIFFERENTIAL", 0.5))
        min_on = max(0.0, self._real("COMPRESSOR_MIN_ON_S", 120.0))
        min_off = max(0.0, self._real("COMPRESSOR_MIN_OFF_S", 180.0))
        compressor = bool(t["COMPRESSOR_RUNNING"])

        # Thermostat demand uses hysteresis; the threshold depends on state.
        if compressor:
            demand = room > setpoint - differential
        else:
            demand = room >= setpoint + differential

        if enabled and mode in {"COOLING", "COOL", "DRY", "AUTO"}:
            cooling_allowed = True
        else:
            cooling_allowed = False

        if not cooling_allowed:
            compressor = False
        elif compressor:
            if not demand and self._compressor_on_elapsed_s >= min_on:
                compressor = False
        elif demand and self._compressor_off_elapsed_s >= min_off:
            compressor = True

        if compressor:
            self._compressor_on_elapsed_s += dt_s
            self._compressor_off_elapsed_s = 0.0
        else:
            self._compressor_off_elapsed_s += dt_s
            self._compressor_on_elapsed_s = 0.0

        requested_fan = str(t["FINAL_FAN"]).upper()
        if requested_fan not in {"AUTO", "LOW", "MEDIUM", "HIGH", "OFF"}:
            requested_fan = "AUTO"

        if enabled and requested_fan != "OFF":
            fan_running = True
        else:
            fan_running = False

        if not fan_running:
            actual_fan = "OFF"
        elif requested_fan == "AUTO":
            error = room - setpoint
            if error >= 2.0:
                actual_fan = "HIGH"
            elif error >= 1.0:
                actual_fan = "MEDIUM"
            else:
                actual_fan = "LOW"
        else:
            actual_fan = requested_fan

        if actual_fan == "HIGH":
            fan_power = 90.0
        elif actual_fan == "MEDIUM":
            fan_power = 65.0
        elif actual_fan == "LOW":
            fan_power = 40.0
        else:
            fan_power = 0.0

        if bool(t["SIM_OVERCURRENT_FAULT"]):
            current = 20.0
        elif compressor:
            current = 8.0
        elif fan_running:
            current = fan_power / 230.0
        else:
            current = 0.0

        t["COMPRESSOR_RUNNING"] = compressor
        t["HVAC_RUNNING"] = fan_running or compressor
        t["COOLING_DEMAND"] = bool(demand and cooling_allowed)
        t["COMPRESSOR_LOCKOUT"] = bool(
            cooling_allowed
            and demand
            and not compressor
            and self._compressor_off_elapsed_s < min_off
        )
        t["COMPRESSOR_RUNTIME_S"] = self._compressor_on_elapsed_s
        t["COMPRESSOR_OFFTIME_S"] = self._compressor_off_elapsed_s
        t["ACTUAL_FAN_SPEED"] = actual_fan
        t["FAN_MAX"] = actual_fan == "HIGH"
        t["CURRENT"] = current
        t["FAN_POWER"] = fan_power

        if compressor:
            target_supply = room - 10.0
        elif fan_running:
            target_supply = room - 0.5
        else:
            target_supply = room
        if bool(t["SIM_ANTI_FREEZE_FAULT"]):
            target_supply = 2.0
        if dt_s > 0.0:
            response = min(1.0, dt_s / 20.0)
        else:
            response = 0.0
        supply = self._real("SUPPLY_AIR_TEMP", target_supply)
        t["SUPPLY_AIR_TEMP"] = supply + (target_supply - supply) * response

        if bool(t["SIM_LOW_PRESSURE_FAULT"]):
            t["SUCTION_PRESSURE"] = 65.0
        elif compressor:
            t["SUCTION_PRESSURE"] = 120.7
        else:
            t["SUCTION_PRESSURE"] = 155.0

        if compressor:
            t["SUCTION_TEMP"] = 12.0
        else:
            t["SUCTION_TEMP"] = room

        outdoor = self._real("OUTDOOR_TEMP", 35.0)
        discharge = self._real("DISCHARGE_TEMP", outdoor + 2.0)
        if compressor:
            discharge_target = min(105.0, max(55.0, outdoor + 30.0))
        else:
            discharge_target = outdoor + 2.0
        if bool(t["SIM_HIGH_DISCHARGE_TEMP_FAULT"]):
            discharge_target = 125.0
        if dt_s > 0.0:
            discharge_response = min(1.0, dt_s / 45.0)
        else:
            discharge_response = 0.0
        t["DISCHARGE_TEMP"] = (
            discharge + (discharge_target - discharge) * discharge_response
        )
        if bool(t["SIM_HIGH_PRESSURE_FAULT"]):
            t["DISCHARGE_PRESSURE"] = 560.0
        elif compressor:
            t["DISCHARGE_PRESSURE"] = min(
                480.0, max(250.0, 280.0 + (outdoor - 20.0) * 4.0)
            )
        else:
            t["DISCHARGE_PRESSURE"] = 155.0

        heat_gain_c_per_s = (outdoor - room) / 14400.0
        if compressor:
            cooling_c_per_s = 0.0030
        else:
            cooling_c_per_s = 0.0
        room += (heat_gain_c_per_s - cooling_c_per_s) * dt_s
        t["ROOM_TEMP"] = min(50.0, max(5.0, room))
        t["RETURN_AIR_TEMP"] = t["ROOM_TEMP"]

        humidity = self._real("HUMIDITY", 55.0)
        if compressor:
            humidity_target = 48.0
        else:
            humidity_target = 58.0
        humidity += (humidity_target - humidity) * min(1.0, dt_s / 3600.0)
        t["HUMIDITY"] = min(100.0, max(0.0, humidity))
        if bool(t["SIM_SENSOR_FAULT"]):
            t["RETURN_AIR_TEMP"] = 999.0

    def _calculations(self, dt_s: float) -> None:
        t = self.tags

        # B_DT: supply/return air temperature difference.
        t["DELTA_T"] = float(t["RETURN_AIR_TEMP"]) - float(t["SUPPLY_AIR_TEMP"])

        # B_VA, B_W and B_KW: electrical power chain.
        t["_VA"] = float(t["VOLTAGE"]) * float(t["CURRENT"])
        t["TOTAL_POWER_W"] = t["_VA"] * float(t["POWER_FACTOR"])
        t["KW"] = t["TOTAL_POWER_W"] / 1000.0

        # B_PT: R410A suction saturation temperature.
        try:
            t["SAT_TEMP"] = saturation_temp_r410a_psig(float(t["SUCTION_PRESSURE"]))
            t["SAT_TEMP_VALID"] = True
        except ValueError:
            t["SAT_TEMP"] = 0.0
            t["SAT_TEMP_VALID"] = False

        # B_SH and B_DEV: superheat and deviation from target.
        t["SUPERHEAT"] = float(t["SUCTION_TEMP"]) - float(t["SAT_TEMP"])
        t["SH_DEVIATION"] = t["SUPERHEAT"] - float(t["TARGET_SH"])

        # B_REF_LEVEL and B_REF_STATUS: diagnostic estimate is valid only
        # while the compressor is running.
        t["REFRIG_ESTIMATE_VALID"] = bool(
            t["COMPRESSOR_RUNNING"] and t["SAT_TEMP_VALID"]
        )
        if bool(t["REFRIG_ESTIMATE_VALID"]):
            t["REFRIG_LEVEL_EST_PCT"] = estimate_level_percent(
                superheat_deviation_c=float(t["SH_DEVIATION"]),
                sensitivity_pct_per_c=float(t["REFRIG_LEVEL_SENSITIVITY"]),
            )
        else:
            t["REFRIG_LEVEL_EST_PCT"] = 0.0
        t["REFRIG_LEVEL_STATUS"] = classify_level(
            estimated_level_pct=float(t["REFRIG_LEVEL_EST_PCT"]),
            valid=bool(t["REFRIG_ESTIMATE_VALID"]),
        )

        # B_WB: Stull wet-bulb approximation.
        room = float(t["ROOM_TEMP"])
        rh = max(0.0, min(100.0, float(t["HUMIDITY"])))
        t["WET_BULB"] = (
            room * atan(0.151977 * sqrt(rh + 8.313659))
            + atan(room + rh)
            - atan(rh - 1.676331)
            + 0.00391838 * rh**1.5 * atan(0.023101 * rh)
            - 4.686035
        )

        # B_FAN_DIFF/PCT, B_TOTAL_DIFF/PCT and B_DT_DIFF/PCT.
        t["FAN_POWER_DIFF_W"] = float(t["FAN_POWER"]) - float(t["BASELINE_FAN_POWER"])
        t["FAN_POWER_CHANGE_PCT"] = self._percent_change(
            float(t["FAN_POWER"]), float(t["BASELINE_FAN_POWER"])
        )
        t["TOTAL_POWER_DIFF_W"] = float(t["TOTAL_POWER_W"]) - float(
            t["BASELINE_TOTAL_POWER_W"]
        )
        t["TOTAL_POWER_CHANGE_PCT"] = self._percent_change(
            float(t["TOTAL_POWER_W"]), float(t["BASELINE_TOTAL_POWER_W"])
        )
        t["DELTA_T_DIFF_C"] = float(t["DELTA_T"]) - float(t["BASELINE_DELTA_T"])
        t["DELTA_T_CHANGE_PCT"] = self._percent_change(
            float(t["DELTA_T"]), float(t["BASELINE_DELTA_T"])
        )

        # Built-in KWH accumulator.
        kw = float(t["KW"])
        if not isfinite(kw) or kw < 0.0:
            kw = 0.0
        self.energy_kwh += kw * dt_s / 3600.0
        t["KWH"] = self.energy_kwh

        # B_TARIFF_COST.
        cost, currency = tariff_increment_cost(
            profile=str(t["TARIFF_PROFILE"]),
            base_kwh=float(t["MONTHLY_BASE_KWH"]),
            ac_kwh=float(t["KWH"]),
            custom_rate=float(t["CUSTOM_TARIFF_RATE"]),
        )
        t["COST"] = cost
        t["CURRENCY"] = currency

    def _alarms(self, dt_s: float) -> None:
        t = self.tags

        # FILTER_RESET rising edge: capture clean baselines and clear filter
        # timer/latch before evaluating the current scan's filter condition.
        filter_reset = bool(t["FILTER_RESET"])
        rising_edge = filter_reset and not self._filter_reset_previous
        actual_speed = str(t["ACTUAL_FAN_SPEED"]).upper()
        nominal_power_by_speed = {
            "LOW": 40.0,
            "MEDIUM": 65.0,
            "HIGH": 90.0,
        }
        speed_nominal_power = nominal_power_by_speed.get(actual_speed, 0.0)
        capture_allowed = bool(
            rising_edge
            and isfinite(float(t["FAN_POWER"]))
            and isfinite(float(t["DELTA_T"]))
            and t["HVAC_RUNNING"]
            and t["COMPRESSOR_RUNNING"]
            and speed_nominal_power > 0.0
            and float(t["FAN_POWER"]) > 1.0
            and float(t["DELTA_T"]) >= 3.0
        )
        t["FILTER_CAPTURE_ALLOWED"] = capture_allowed
        t["FILTER_CAPTURE_REJECTED"] = bool(rising_edge and not capture_allowed)
        if capture_allowed:
            if actual_speed == "HIGH":
                t["BASELINE_DELTA_T"] = float(t["DELTA_T"])
            normalized_high_power = (
                float(t["FAN_POWER"]) * 90.0 / speed_nominal_power
            )
            t["BASELINE_FAN_POWER"] = normalized_high_power
            t["BASELINE_FAN_POWER_HIGH"] = normalized_high_power
            t["BASELINE_FAN_POWER_MEDIUM"] = (
                normalized_high_power * 65.0 / 90.0
            )
            t["BASELINE_FAN_POWER_LOW"] = (
                normalized_high_power * 40.0 / 90.0
            )
            t["FILTER_BASELINE_VALID"] = True
            t["FAN_POWER_DIFF_W"] = 0.0
            t["FAN_POWER_CHANGE_PCT"] = 0.0
            t["DELTA_T_DIFF_C"] = 0.0
            t["DELTA_T_CHANGE_PCT"] = 0.0
            t["FILTER_ALARM_COND"] = False
            self._timer_elapsed_s["B_F_TON"] = 0.0
            self._latches["B_F_SR"] = False
            t["_F_TIMER"] = False
            t["CLEAN_FILTER_ALARM"] = False
        self._filter_reset_previous = filter_reset

        # B_LOW_DT / B_HIGH_SH / B_LOW_SP / B_LR_AND.
        t["LOW_DELTA_T"] = float(t["DELTA_T"]) < 3.0
        t["HIGH_SUPERHEAT"] = float(t["SUPERHEAT"]) > 10.0
        t["LOW_SUCTION_PRESSURE"] = float(t["SUCTION_PRESSURE"]) < 90.0
        t["LOW_REFRIG_COND"] = bool(
            t["COMPRESSOR_RUNNING"]
            and t["LOW_DELTA_T"]
            and t["HIGH_SUPERHEAT"]
            and t["LOW_SUCTION_PRESSURE"]
        )

        # B_LR_TON (10 min) and B_LR_SR (manual alarm reset).
        t["_LR_TIMER"] = self._ton(
            "B_LR_TON", bool(t["LOW_REFRIG_COND"]), 600.0, dt_s
        )
        t["LOW_REFRIG_ALARM"] = self._sr(
            "B_LR_SR", bool(t["_LR_TIMER"]), bool(t["ALARM_RESET"])
        )

        # B_DW_OR / B_DW_AND / B_DW_TON (10 min, non-latching).
        t["DOOR_WINDOW_OPEN"] = bool(t["DOOR_OPEN"] or t["WINDOW_OPEN"])
        t["DOOR_ALARM_COND"] = bool(t["HVAC_RUNNING"] and t["DOOR_WINDOW_OPEN"])
        t["DOOR_WINDOW_ALARM"] = self._ton(
            "B_DW_TON", bool(t["DOOR_ALARM_COND"]), 600.0, dt_s
        )

        # B_DR_TON: drain alarm is delayed 15 s and clears with the input.
        t["DRAIN_ALARM"] = self._ton(
            "B_DR_TON", bool(t["DRAIN_LEVEL_HIGH"]), 15.0, dt_s
        )

        # B_FILTER / B_F_TON / B_F_SR.
        changes = (
            float(t["FAN_POWER_CHANGE_PCT"]),
            float(t["TOTAL_POWER_CHANGE_PCT"]),
            float(t["DELTA_T_CHANGE_PCT"]),
        )
        valid_changes = all(isfinite(value) for value in changes)
        t["FILTER_ALARM_COND"] = bool(
            t["FAN_MAX"]
            and not t["LOW_REFRIG_ALARM"]
            and valid_changes
            and abs(float(t["DELTA_T_CHANGE_PCT"])) >= 15.0
            and (
                abs(float(t["FAN_POWER_CHANGE_PCT"])) >= 10.0
                or abs(float(t["TOTAL_POWER_CHANGE_PCT"])) >= 10.0
            )
        )
        t["_F_TIMER"] = self._ton(
            "B_F_TON", bool(t["FILTER_ALARM_COND"]), 1800.0, dt_s
        )
        t["CLEAN_FILTER_ALARM"] = self._sr(
            "B_F_SR", bool(t["_F_TIMER"]), capture_allowed
        )

        # B_SENSOR_FAULT / B_SENSOR_FAULT_TON.
        measured = (
            float(t["RETURN_AIR_TEMP"]), float(t["SUPPLY_AIR_TEMP"]),
            float(t["SUCTION_PRESSURE"]), float(t["DISCHARGE_PRESSURE"]),
            float(t["SUCTION_TEMP"]), float(t["DISCHARGE_TEMP"]),
            float(t["HUMIDITY"]), float(t["CURRENT"]), float(t["VOLTAGE"]),
        )
        ranges = (
            (-20.0, 60.0), (-30.0, 50.0), (0.0, 600.0),
            (0.0, 700.0), (-50.0, 100.0), (-50.0, 160.0),
            (0.0, 100.0), (0.0, 100.0), (100.0, 300.0),
        )
        t["SENSOR_FAULT_CONDITION"] = any(
            not isfinite(value) or value < low or value > high
            for value, (low, high) in zip(measured, ranges)
        )
        t["SENSOR_FAULT_ALARM"] = self._ton(
            "B_SENSOR_FAULT_TON", bool(t["SENSOR_FAULT_CONDITION"]), 5.0, dt_s
        )

        # B_MASTER.
        t["MASTER_ALARM"] = bool(
            t["LOW_REFRIG_ALARM"]
            or t["DOOR_WINDOW_ALARM"]
            or t["DRAIN_ALARM"]
            or t["CLEAN_FILTER_ALARM"]
            or t["SENSOR_FAULT_ALARM"]
        )

    def _trips(self, dt_s: float) -> None:
        t = self.tags

        # B_FATAL_TRIP.
        t["FATAL_TRIP"] = not bool(t["NO_FATAL"])

        # B_PRESSURE_MARGIN / B_LOW_PRESSURE_TRIP.  The low-pressure input
        # must be continuously invalid with the compressor running for 5 s.
        t["_PRESSURE_TRIP_MARGIN"] = float(t["SUCTION_PRESSURE"]) - float(
            t["LOW_PRESSURE_TRIP_LIMIT"]
        )
        pressure_invalid = t["_PRESSURE_TRIP_MARGIN"] < 0.0
        if pressure_invalid and bool(t["COMPRESSOR_RUNNING"]):
            self._low_pressure_trip_elapsed_s += dt_s
        else:
            self._low_pressure_trip_elapsed_s = 0.0
        t["LOW_PRESSURE_TRIP"] = self._low_pressure_trip_elapsed_s >= 5.0

        # B_CURRENT_MARGIN / B_OVERCURRENT_TRIP.  Overcurrent must persist
        # while the compressor is running for 2 s.
        t["_CURRENT_TRIP_MARGIN"] = float(t["CURRENT"]) - float(t["MAX_CURRENT_LIMIT"])
        current_invalid = t["_CURRENT_TRIP_MARGIN"] > 0.0
        if current_invalid and bool(t["COMPRESSOR_RUNNING"]):
            self._overcurrent_trip_elapsed_s += dt_s
        else:
            self._overcurrent_trip_elapsed_s = 0.0
        t["OVERCURRENT_TRIP"] = self._overcurrent_trip_elapsed_s >= 2.0

        # B_HIGH_PRESSURE_*: compressor discharge pressure above its limit
        # for three continuous seconds.
        t["_HIGH_PRESSURE_MARGIN"] = float(t["DISCHARGE_PRESSURE"]) - float(
            t["HIGH_PRESSURE_TRIP_LIMIT"]
        )
        t["_HIGH_PRESSURE_RAW"] = t["_HIGH_PRESSURE_MARGIN"] > 0.0
        t["_HIGH_PRESSURE_COND"] = bool(
            t["COMPRESSOR_RUNNING"] and t["_HIGH_PRESSURE_RAW"]
        )
        t["HIGH_PRESSURE_TRIP"] = self._ton(
            "B_HIGH_PRESSURE_TON", bool(t["_HIGH_PRESSURE_COND"]), 3.0, dt_s
        )

        # B_HIGH_DISCH_TEMP_*: delayed compressor discharge-temperature trip.
        t["_DISCH_TEMP_MARGIN"] = float(t["DISCHARGE_TEMP"]) - float(
            t["HIGH_DISCHARGE_TEMP_TRIP_LIMIT"]
        )
        t["_HIGH_DISCH_TEMP_RAW"] = t["_DISCH_TEMP_MARGIN"] > 0.0
        t["_HIGH_DISCH_TEMP_COND"] = bool(
            t["COMPRESSOR_RUNNING"] and t["_HIGH_DISCH_TEMP_RAW"]
        )
        t["HIGH_DISCHARGE_TEMP_TRIP"] = self._ton(
            "B_HIGH_DISCH_TEMP_TON", bool(t["_HIGH_DISCH_TEMP_COND"]), 10.0, dt_s
        )

        # B_ANTI_FREEZE_*: supply air below the configured limit for 30 s.
        t["_ANTI_FREEZE_MARGIN"] = float(t["SUPPLY_AIR_TEMP"]) - float(
            t["ANTI_FREEZE_TRIP_LIMIT"]
        )
        t["_ANTI_FREEZE_RAW"] = t["_ANTI_FREEZE_MARGIN"] < 0.0
        t["_ANTI_FREEZE_COND"] = bool(
            t["COMPRESSOR_RUNNING"] and t["_ANTI_FREEZE_RAW"]
        )
        t["ANTI_FREEZE_TRIP"] = self._ton(
            "B_ANTI_FREEZE_TON", bool(t["_ANTI_FREEZE_COND"]), 30.0, dt_s
        )

        # B_SAFETY_TRIP_OR / B_SAFETY_TRIP_LATCH.
        t["SAFETY_TRIP_CONDITION"] = bool(
            t["FATAL_TRIP"]
            or t["DRAIN_LEVEL_HIGH"]
            or t["LOW_PRESSURE_TRIP"]
            or t["OVERCURRENT_TRIP"]
            or t["HIGH_PRESSURE_TRIP"]
            or t["HIGH_DISCHARGE_TEMP_TRIP"]
            or t["ANTI_FREEZE_TRIP"]
            or t["SENSOR_FAULT_ALARM"]
        )
        t["SAFETY_TRIP_LATCHED"] = self._sr(
            "B_SAFETY_TRIP_LATCH",
            bool(t["SAFETY_TRIP_CONDITION"]),
            bool(t["SAFETY_RESET"]),
        )

        # A trip consumes START immediately.  Reset restores permissive only;
        # the unit cannot automatically restart after the condition clears.
        if bool(t["SAFETY_TRIP_LATCHED"]):
            t["AC_RUN_COMMAND"] = False
            t["COMPRESSOR_RUNNING"] = False
            t["HVAC_RUNNING"] = False
            t["CURRENT"] = 0.0

    def _permissive(self) -> None:
        t = self.tags

        # B_NOT_TRIP_LATCH / B_NOT_TRIP_ACTIVE / B_RESTART_REQUIRED.
        t["PERMISSIVE_TO_START"] = not bool(t["SAFETY_TRIP_LATCHED"])
        t["_TRIP_CONDITION_CLEAR"] = not bool(t["SAFETY_TRIP_CONDITION"])
        t["RESTART_REQUIRED"] = bool(
            t["SAFETY_TRIP_LATCHED"] and t["_TRIP_CONDITION_CLEAR"]
        )

    def _modes(self, dt_s: float) -> None:
        t = self.tags

        # B_NOT_BYPASS / B_SMART_ACTIVE / B_WATER_TRIP.
        t["_NOT_BYPASS"] = not bool(t["LOGIC_BYPASS"])
        t["SMART_CONTROL_ACTIVE"] = bool(t["SMART_MODE"] and t["_NOT_BYPASS"])
        t["WATER_TRIP"] = bool(t["DRAIN_LEVEL_HIGH"] or t["DRAIN_ALARM"])

        # B_NOT_P / B_EMPTY_AND / B_EMPTY_TON (10 min).
        t["_NOT_PRESENCE"] = not bool(t["PRESENCE"])
        t["_EMPTY_COND"] = bool(
            t["HVAC_RUNNING"] and t["LOCATION_AWAY"] and t["_NOT_PRESENCE"]
        )
        t["EMPTY_ROOM"] = self._ton(
            "B_EMPTY_TON", bool(t["_EMPTY_COND"]), 600.0, dt_s
        )

        # B_HUM.
        t["HIGH_HUMIDITY"] = float(t["HUMIDITY"]) > 65.0

        # B_MODE_SELECT: explicit priority from highest to lowest.
        if bool(t["WATER_TRIP"]):
            t["ACTIVE_MODE"] = "WATER_LEVEL_TRIP"
        elif bool(t["SAFETY_TRIP_CONDITION"]):
            t["ACTIVE_MODE"] = "SAFETY_OFF"
        elif not bool(t["PERMISSIVE_TO_START"]):
            t["ACTIVE_MODE"] = "IDLE"
        elif bool(t["LOGIC_BYPASS"]) or not bool(t["SMART_CONTROL_ACTIVE"]):
            t["ACTIVE_MODE"] = "LOGIC_BYPASS"
        elif bool(t["DOOR_WINDOW_OPEN"]) or bool(t["EMPTY_ROOM"]):
            t["ACTIVE_MODE"] = "MAINTAIN_MIN_COOLING"
        elif bool(t["HIGH_HUMIDITY"]):
            t["ACTIVE_MODE"] = "DRY_MODE"
        elif bool(t["LOCATION_IN_ZONE"]):
            t["ACTIVE_MODE"] = "PRE_COOLING"
        elif bool(t["LOCATION_HOME"]) or bool(t["PRESENCE"]):
            t["ACTIVE_MODE"] = "NORMAL_OPERATION"
        else:
            t["ACTIVE_MODE"] = "IDLE"

        # B_MODE_SP: mode-specific target with safe 16..30 C limits.
        normal_sp = min(30.0, max(16.0, float(t["NORMAL_SETPOINT"])))
        if t["ACTIVE_MODE"] == "MAINTAIN_MIN_COOLING":
            t["FINAL_SP"] = min(30.0, normal_sp + 2.0)
        elif t["ACTIVE_MODE"] == "PRE_COOLING":
            t["FINAL_SP"] = max(16.0, normal_sp - 2.0)
        else:
            t["FINAL_SP"] = normal_sp

        # B_MODE_FAN.
        if t["ACTIVE_MODE"] in {"SAFETY_OFF", "WATER_LEVEL_TRIP", "IDLE"}:
            t["FINAL_FAN"] = "OFF"
        elif t["ACTIVE_MODE"] in {"MAINTAIN_MIN_COOLING", "DRY_MODE"}:
            t["FINAL_FAN"] = "LOW"
        elif t["ACTIVE_MODE"] == "PRE_COOLING":
            t["FINAL_FAN"] = "HIGH"
        else:
            t["FINAL_FAN"] = str(t["NORMAL_FAN"])

        # B_MODE_AC.
        if t["ACTIVE_MODE"] in {"SAFETY_OFF", "WATER_LEVEL_TRIP", "IDLE"}:
            t["FINAL_MODE"] = "OFF"
        elif t["ACTIVE_MODE"] == "DRY_MODE":
            t["FINAL_MODE"] = "DRY"
        elif t["ACTIVE_MODE"] in {"MAINTAIN_MIN_COOLING", "PRE_COOLING"}:
            t["FINAL_MODE"] = "COOLING"
        else:
            t["FINAL_MODE"] = str(t["NORMAL_MODE"])

        # B_MODE_ENABLE: an explicit operator START is always required.
        if t["ACTIVE_MODE"] in {"SAFETY_OFF", "WATER_LEVEL_TRIP", "IDLE"}:
            t["HVAC_ENABLE_CMD"] = False
        elif bool(t["AC_RUN_COMMAND"]):
            t["HVAC_ENABLE_CMD"] = True
        else:
            t["HVAC_ENABLE_CMD"] = False

    def _unit_status(self) -> None:
        """B_FAN_CURRENT, B_FILTER_LIFE and B_AC_STATUS_LED."""
        t = self.tags

        voltage = self._real("VOLTAGE", 0.0)
        power_factor = self._real("POWER_FACTOR", 0.0)
        apparent_power_factor = voltage * power_factor
        if apparent_power_factor > 1e-9:
            t["FAN_CURRENT"] = max(
                0.0,
                self._real("FAN_POWER", 0.0) / apparent_power_factor,
            )
        else:
            t["FAN_CURRENT"] = 0.0

        fan_power = self._real("FAN_POWER", 0.0)
        actual_speed = str(t["ACTUAL_FAN_SPEED"]).upper()
        baseline_fan_power = {
            "LOW": self._real("BASELINE_FAN_POWER_LOW", 40.0),
            "MEDIUM": self._real("BASELINE_FAN_POWER_MEDIUM", 65.0),
            "HIGH": self._real("BASELINE_FAN_POWER_HIGH", 90.0),
        }.get(actual_speed, 0.0)
        t["FILTER_LIFE_REFERENCE_W"] = baseline_fan_power
        # A stopped fan is not a clean-filter reading. Preserve the latest
        # valid estimate; AUTO is already resolved into ACTUAL_FAN_SPEED.
        if fan_power > 1e-9 and baseline_fan_power > 1e-9:
            watt_difference_pct = (
                abs(fan_power - baseline_fan_power)
                / baseline_fan_power
                * 100.0
            )
            t["FILTER_LIFE_PCT"] = min(
                100.0,
                max(0.0, 100.0 - watt_difference_pct),
            )

        if bool(t["SAFETY_TRIP_LATCHED"]):
            t["AC_STATUS_LED"] = "RED"
        elif bool(t["MASTER_ALARM"]):
            t["AC_STATUS_LED"] = "YELLOW"
        elif bool(t["HVAC_RUNNING"]):
            t["AC_STATUS_LED"] = "GREEN"
        else:
            t["AC_STATUS_LED"] = "OFF"

    def _refresh_flags(self) -> None:
        """Copy every visible FLAG alias from its final canonical source."""
        for alias, mapped_source in FLAG_SOURCE_MAP.items():
            source = mapped_source
            visited = {alias}
            while source in FLAG_SOURCE_MAP and source not in visited:
                visited.add(source)
                source = FLAG_SOURCE_MAP[source]
            if source in self.tags:
                self.tags[alias] = self.tags[source]


def run_scan_example() -> dict[str, Any]:
    """Small usage example for scripts or an interactive Python session."""
    program = SmartACIFProgram()
    program.scan(1.0, {"AC_RUN_COMMAND": True, "NORMAL_SETPOINT": 22.0})
    return program.scan(1.0)


if __name__ == "__main__":
    snapshot = run_scan_example()
    for tag in (
        "ACTIVE_MODE",
        "PERMISSIVE_TO_START",
        "HVAC_ENABLE_CMD",
        "COMPRESSOR_RUNNING",
        "ROOM_TEMP",
        "FINAL_SP",
        "MASTER_ALARM",
        "SAFETY_TRIP_LATCHED",
    ):
        print(f"{tag}: {snapshot[tag]}")
