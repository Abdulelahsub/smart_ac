"""Parity and safety tests for the reviewed IF-statement reference program."""

from __future__ import annotations

from math import isclose, isnan
import unittest

from logic_if_statements import SmartACIFProgram
from logic_model import LogicModel


PARITY_TAGS = (
    "RETURN_AIR_TEMP", "SUPPLY_AIR_TEMP", "DISCHARGE_PRESSURE",
    "DELTA_T", "TOTAL_POWER_W", "KW", "KWH", "COST", "SAT_TEMP",
    "SAT_TEMP_VALID", "REFRIG_ESTIMATE_VALID",
    "SUPERHEAT", "SH_DEVIATION", "WET_BULB", "LOW_REFRIG_ALARM",
    "DOOR_WINDOW_ALARM", "DRAIN_ALARM", "CLEAN_FILTER_ALARM",
    "MASTER_ALARM", "LOW_PRESSURE_TRIP", "OVERCURRENT_TRIP",
    "HIGH_PRESSURE_TRIP", "HIGH_DISCHARGE_TEMP_TRIP",
    "ANTI_FREEZE_TRIP", "SENSOR_FAULT_ALARM",
    "SAFETY_TRIP_CONDITION", "SAFETY_TRIP_LATCHED",
    "PERMISSIVE_TO_START", "RESTART_REQUIRED", "ACTIVE_MODE",
    "FINAL_SP", "FINAL_FAN", "FINAL_MODE", "HVAC_ENABLE_CMD",
    "AC_RUN_COMMAND", "COMPRESSOR_RUNNING", "HVAC_RUNNING",
    "ROOM_TEMP", "HUMIDITY", "CURRENT", "ACTUAL_FAN_SPEED",
    "FAN_CURRENT", "FILTER_LIFE_PCT", "AC_STATUS_LED",
    "FILTER_LIFE_REFERENCE_W", "BASELINE_FAN_POWER_LOW",
    "BASELINE_FAN_POWER_MEDIUM", "BASELINE_FAN_POWER_HIGH",
)


class IFLogicTests(unittest.TestCase):
    def assert_tag_equal(self, left, right, tag: str) -> None:
        left_value = left.signals[tag].value
        right_value = right.tags[tag]
        if (
            isinstance(left_value, (int, float))
            and not isinstance(left_value, bool)
        ):
            left_number = float(left_value)
            right_number = float(right_value)
            if isnan(left_number) and isnan(right_number):
                return
            self.assertTrue(
                isclose(left_number, right_number, rel_tol=1e-10, abs_tol=1e-10),
                f"{tag}: FBD={left_value!r}, IF={right_value!r}",
            )
        else:
            self.assertEqual(left_value, right_value, tag)

    def run_parity_steps(self, steps) -> None:
        fbd = LogicModel()
        if_program = SmartACIFProgram()
        for dt_s, inputs in steps:
            for tag, value in inputs.items():
                fbd.signals[tag].value = value
                if_program.tags[tag] = value
            fbd.execute_scan(dt_s)
            if_program.scan(dt_s)
            for tag in PARITY_TAGS:
                self.assert_tag_equal(fbd, if_program, tag)

    def test_normal_modes_and_alarm_parity(self) -> None:
        self.run_parity_steps(
            [(1.0, {"AC_RUN_COMMAND": True})] * 3
            + [(30.0, {})] * 5
            + [(1.0, {"HUMIDITY": 75.0})]
            + [(1.0, {"DOOR_OPEN": True})]
        )

    def test_trip_reset_and_manual_restart_parity(self) -> None:
        self.run_parity_steps(
            [(1.0, {"AC_RUN_COMMAND": True})] * 3
            + [(1.0, {"SIM_OVERCURRENT_FAULT": True})] * 3
            + [(1.0, {"SIM_OVERCURRENT_FAULT": False})]
            + [(1.0, {"SAFETY_RESET": True})]
            + [(1.0, {"SAFETY_RESET": False})]
            + [(1.0, {"AC_RUN_COMMAND": True})]
        )

    def test_new_protection_parity(self) -> None:
        for fault_tag, scans, dt_s in (
            ("SIM_HIGH_PRESSURE_FAULT", 5, 1.0),
            ("SIM_HIGH_DISCHARGE_TEMP_FAULT", 8, 10.0),
            ("SIM_ANTI_FREEZE_FAULT", 4, 15.0),
            ("SIM_SENSOR_FAULT", 6, 1.0),
        ):
            with self.subTest(fault=fault_tag):
                self.run_parity_steps(
                    [(1.0, {"AC_RUN_COMMAND": True})]
                    + [(dt_s, {fault_tag: True})] * scans
                )

    def test_trip_keeps_operator_setpoint(self) -> None:
        program = SmartACIFProgram()
        result = program.scan(
            1.0,
            {
                "NORMAL_SETPOINT": 24.0,
                "AC_RUN_COMMAND": True,
                "DRAIN_LEVEL_HIGH": True,
            },
        )
        self.assertEqual(result["FINAL_SP"], 24.0)
        self.assertEqual(result["FINAL_MODE"], "OFF")
        self.assertFalse(result["HVAC_ENABLE_CMD"])

    def test_off_state_filter_reset_does_not_capture_zero_baseline(self) -> None:
        program = SmartACIFProgram()
        old_fan_baseline = program.tags["BASELINE_FAN_POWER"]
        old_speed_baselines = (
            program.tags["BASELINE_FAN_POWER_LOW"],
            program.tags["BASELINE_FAN_POWER_MEDIUM"],
            program.tags["BASELINE_FAN_POWER_HIGH"],
        )
        program.scan(1.0, {"FILTER_RESET": True})
        self.assertEqual(program.tags["BASELINE_FAN_POWER"], old_fan_baseline)
        self.assertEqual(
            (
                program.tags["BASELINE_FAN_POWER_LOW"],
                program.tags["BASELINE_FAN_POWER_MEDIUM"],
                program.tags["BASELINE_FAN_POWER_HIGH"],
            ),
            old_speed_baselines,
        )
        self.assertFalse(program.tags["CLEAN_FILTER_ALARM"])

    def test_low_speed_filter_capture_parity(self) -> None:
        self.run_parity_steps(
            [
                (1.0, {"NORMAL_FAN": "LOW", "AC_RUN_COMMAND": True}),
                (20.0, {}),
                (1.0, {"FILTER_RESET": True}),
            ]
        )


if __name__ == "__main__":
    unittest.main()
