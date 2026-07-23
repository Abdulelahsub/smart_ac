from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from function_blocks import (
    TAG_BLOCK_HEIGHT,
    TAG_BLOCK_WIDTH,
    BlockKind,
    DataType,
    FBDBlock,
)
from logic_model import LogicModel
from project_io import load_project, save_project_atomic
from excel_export import export_readings_xlsx
from event_log import EventLog
from r410a_pt import saturation_temp_r410a_psig
from refrigerant_level import classify_level, estimate_level_percent
from tariffs import TARIFF_PROFILES, tariff_increment_cost
from validation import parse_typed_value, validate_signal_value


class CalculationTests(unittest.TestCase):
    def test_default_one_hour(self) -> None:
        model = LogicModel()
        model.execute_scan(1.0)
        model.signals["AC_RUN_COMMAND"].value = True
        for _ in range(3600):
            model.execute_scan(1.0)
        # A thermostat-controlled fixed-speed unit cycles instead of drawing
        # full compressor power continuously for the entire hour.
        self.assertGreater(model.signals["KWH"].value, 0.0)
        self.assertLess(model.signals["KWH"].value, 1.748)
        self.assertEqual(model.signals["KWH"].unit, "kWh")
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "NORMAL_OPERATION")

    def test_split_ac_compressor_hysteresis_and_anti_short_cycle(self) -> None:
        model = LogicModel()
        model.execute_scan(1.0)
        model.signals["AC_RUN_COMMAND"].value = True
        model.execute_scan(1.0)
        model.execute_scan(1.0)
        self.assertTrue(model.signals["COMPRESSOR_RUNNING"].value)

        model.signals["ROOM_TEMP"].value = 21.0
        model._compressor_on_elapsed_s = 120.0
        model.execute_scan(1.0)
        self.assertFalse(model.signals["COMPRESSOR_RUNNING"].value)

        model.signals["ROOM_TEMP"].value = 24.0
        model.execute_scan(100.0)
        self.assertFalse(model.signals["COMPRESSOR_RUNNING"].value)
        self.assertTrue(model.signals["COMPRESSOR_LOCKOUT"].value)
        model.execute_scan(81.0)
        model.execute_scan(0.1)
        self.assertTrue(model.signals["COMPRESSOR_RUNNING"].value)
        self.assertFalse(model.signals["COMPRESSOR_LOCKOUT"].value)

    def test_auto_mode_allows_thermostat_cooling(self) -> None:
        model = LogicModel()
        model.signals["HVAC_ENABLE_CMD"].value = True
        model.signals["FINAL_MODE"].value = "AUTO"
        model.signals["FINAL_FAN"].value = "AUTO"
        model.signals["ROOM_TEMP"].value = 27.0
        model.signals["FINAL_SP"].value = 22.0
        model.signals["COMPRESSOR_RUNNING"].value = False
        model._compressor_off_elapsed_s = 180.0
        model._update_split_ac(1.0)
        self.assertTrue(model.signals["COMPRESSOR_RUNNING"].value)

    def test_discharge_temperature_tracks_compressor_state(self) -> None:
        model = LogicModel()
        model.signals["HVAC_ENABLE_CMD"].value = True
        model.signals["FINAL_MODE"].value = "COOLING"
        model.signals["ROOM_TEMP"].value = 27.0
        model.signals["FINAL_SP"].value = 22.0
        model.signals["DISCHARGE_TEMP"].value = 37.0
        model._compressor_off_elapsed_s = 180.0
        model._update_split_ac(45.0)
        self.assertTrue(model.signals["COMPRESSOR_RUNNING"].value)
        self.assertGreater(model.signals["DISCHARGE_TEMP"].value, 50.0)

    def test_tariff_crosses_saudi_tier(self) -> None:
        cost, currency = tariff_increment_cost("Saudi Residential", 5999, 2, 0.18)
        self.assertAlmostEqual(cost, 0.48, places=8)
        self.assertEqual(currency, "SAR")

    def test_custom_tariff_currency_is_real_cost_unit(self) -> None:
        for currency in ("SAR", "BHD", "AED", "USD", "EUR"):
            profile = f"Custom {currency} Flat Rate"
            self.assertIn(profile, TARIFF_PROFILES)
            cost, result_currency = tariff_increment_cost(
                profile,
                base_kwh=100.0,
                ac_kwh=12.0,
                custom_rate=0.25,
            )
            self.assertAlmostEqual(cost, 3.0)
            self.assertEqual(result_currency, currency)

    def test_r410a_and_level(self) -> None:
        self.assertAlmostEqual(saturation_temp_r410a_psig(120.7), 5.0)
        self.assertEqual(estimate_level_percent(3.0, 5.0), 85.0)
        self.assertEqual(classify_level(85.0), "SLIGHTLY LOW")
        with self.assertRaises(ValueError):
            saturation_temp_r410a_psig(-1.0)

    def test_trip_requires_manual_reset_before_restart(self) -> None:
        model = LogicModel()
        model.execute_scan(1.0)
        self.assertTrue(model.signals["PERMISSIVE_TO_START"].value)
        self.assertFalse(model.signals["AC_RUN_COMMAND"].value)
        model.signals["AC_RUN_COMMAND"].value = True
        model.execute_scan(1.0)

        model.signals["SIM_OVERCURRENT_FAULT"].value = True
        for _ in range(2):
            model.execute_scan(1.0)
        self.assertTrue(model.signals["OVERCURRENT_TRIP"].value)
        self.assertTrue(model.signals["SAFETY_TRIP_LATCHED"].value)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "SAFETY_OFF")

        model.signals["SIM_OVERCURRENT_FAULT"].value = False
        model.execute_scan(1.0)
        self.assertFalse(model.signals["SAFETY_TRIP_CONDITION"].value)
        self.assertTrue(model.signals["RESTART_REQUIRED"].value)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "IDLE")
        self.assertFalse(model.signals["HVAC_ENABLE_CMD"].value)

        model.signals["SAFETY_RESET"].value = True
        model.execute_scan(1.0)
        model.signals["SAFETY_RESET"].value = False
        model.execute_scan(1.0)
        self.assertFalse(model.signals["SAFETY_TRIP_LATCHED"].value)
        self.assertTrue(model.signals["PERMISSIVE_TO_START"].value)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "NORMAL_OPERATION")
        self.assertFalse(model.signals["AC_RUN_COMMAND"].value)
        self.assertFalse(model.signals["HVAC_ENABLE_CMD"].value)

    def test_low_pressure_is_a_safety_trip(self) -> None:
        model = LogicModel()
        model.execute_scan(1.0)
        model.signals["AC_RUN_COMMAND"].value = True
        model.signals["SIM_LOW_PRESSURE_FAULT"].value = True
        for _ in range(6):
            model.execute_scan(1.0)
        self.assertTrue(model.signals["LOW_PRESSURE_TRIP"].value)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "SAFETY_OFF")

    def test_new_logic_pages_and_currency_unit(self) -> None:
        model = LogicModel()
        model.execute_scan(1.0)
        self.assertIn("Trips", model.blocks_by_page)
        self.assertIn("Permissive To Start", model.blocks_by_page)
        self.assertIn("Unit Status", model.blocks_by_page)
        permissive_ids = {
            block.block_id
            for block in model.blocks_by_page["Permissive To Start"]
        }
        self.assertNotIn("IN_PERM_ALARM_RESET", permissive_ids)
        trip_latch = next(
            block for block in model.blocks_by_page["Trips"]
            if block.block_id == "B_SAFETY_TRIP_LATCH"
        )
        self.assertIn("SAFETY_RESET", trip_latch.inputs)
        self.assertEqual(model.signals["CUSTOM_TARIFF_RATE"].unit, "SAR/kWh")
        self.assertEqual(model.signals["REFRIG_LEVEL_EST_PCT"].unit, "%")

    def test_fan_current_filter_life_and_status_led(self) -> None:
        model = LogicModel()
        model.execute_scan(1.0)
        self.assertEqual(model.signals["FAN_CURRENT"].value, 0.0)
        self.assertEqual(model.signals["FILTER_LIFE_PCT"].value, 100.0)
        self.assertEqual(model.signals["AC_STATUS_LED"].value, "OFF")

        model.signals["AC_RUN_COMMAND"].value = True
        model.execute_scan(1.0)
        model.execute_scan(1.0)
        self.assertAlmostEqual(
            float(model.signals["FAN_CURRENT"].value),
            90.0 / (230.0 * 0.95),
            places=3,
        )
        self.assertEqual(model.signals["FILTER_LIFE_PCT"].value, 100.0)
        self.assertEqual(model.signals["AC_STATUS_LED"].value, "GREEN")

        filter_block = next(
            block for block in model.blocks_by_page["Unit Status"]
            if block.block_id == "B_FILTER_LIFE"
        )
        baseline_block = next(
            block for block in model.blocks_by_page["Unit Status"]
            if block.block_id == "B_ACTIVE_FILTER_BASELINE"
        )
        for speed, fan_power, expected_baseline in (
            ("LOW", 48.0, 40.0),
            ("MEDIUM", 78.0, 65.0),
            ("HIGH", 108.0, 90.0),
        ):
            with self.subTest(speed=speed):
                model.signals["ACTUAL_FAN_SPEED"].value = speed
                model.signals["FAN_POWER"].value = fan_power
                model.signals["REF_STATUS_FILTER_FAN_POWER"].value = fan_power
                model._evaluate_block(baseline_block, 0.0)
                model._evaluate_block(filter_block, 0.0)
                self.assertEqual(
                    model.signals["FILTER_LIFE_REFERENCE_W"].value,
                    expected_baseline,
                )
                self.assertEqual(
                    model.signals["FILTER_LIFE_PCT"].value,
                    80.0,
                )

        led_block = next(
            block for block in model.blocks_by_page["Unit Status"]
            if block.block_id == "B_AC_STATUS_LED"
        )
        model.signals["MASTER_ALARM"].value = True
        model._evaluate_block(led_block, 0.0)
        self.assertEqual(model.signals["AC_STATUS_LED"].value, "YELLOW")

        model.signals["SAFETY_TRIP_LATCHED"].value = True
        model._evaluate_block(led_block, 0.0)
        self.assertEqual(model.signals["AC_STATUS_LED"].value, "RED")

    def test_ac_run_command_controls_enable_output(self) -> None:
        model = LogicModel()
        model.execute_scan(1.0)
        self.assertFalse(model.signals["HVAC_ENABLE_CMD"].value)
        model.signals["AC_RUN_COMMAND"].value = True
        model.execute_scan(1.0)
        self.assertTrue(model.signals["HVAC_ENABLE_CMD"].value)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "NORMAL_OPERATION")

    def test_user_setpoint_and_four_fan_modes_are_applied(self) -> None:
        model = LogicModel()
        model.signals["NORMAL_SETPOINT"].value = 24.0
        model.signals["NORMAL_FAN"].value = "MEDIUM"
        model.execute_scan(1.0)
        self.assertEqual(model.signals["FINAL_SP"].value, 24.0)
        self.assertEqual(model.signals["FINAL_FAN"].value, "MEDIUM")
        model.signals["AC_RUN_COMMAND"].value = True
        model.execute_scan(1.0)
        model.execute_scan(1.0)
        self.assertEqual(model.signals["ACTUAL_FAN_SPEED"].value, "MEDIUM")

    def test_water_trip_uses_water_trip_mode(self) -> None:
        model = LogicModel()
        model.signals["DRAIN_LEVEL_HIGH"].value = True
        model.execute_scan(1.0)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "WATER_LEVEL_TRIP")

    def test_smart_modes_drive_real_commands_without_auto_start(self) -> None:
        model = LogicModel()
        model.signals["NORMAL_SETPOINT"].value = 22.0

        model.signals["DOOR_OPEN"].value = True
        model.execute_scan(1.0)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "MAINTAIN_MIN_COOLING")
        self.assertEqual(model.signals["FINAL_SP"].value, 24.0)
        self.assertEqual(model.signals["FINAL_FAN"].value, "LOW")

        model.signals["DOOR_OPEN"].value = False
        model.signals["HUMIDITY"].value = 75.0
        model.execute_scan(1.0)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "DRY_MODE")
        self.assertEqual(model.signals["FINAL_FAN"].value, "LOW")
        self.assertEqual(model.signals["FINAL_MODE"].value, "DRY")

        model.signals["HUMIDITY"].value = 55.0
        model.signals["LOCATION_IN_ZONE"].value = True
        model.execute_scan(1.0)
        self.assertEqual(model.signals["ACTIVE_MODE"].value, "PRE_COOLING")
        self.assertEqual(model.signals["FINAL_SP"].value, 20.0)
        self.assertEqual(model.signals["FINAL_FAN"].value, "HIGH")
        self.assertFalse(model.signals["HVAC_ENABLE_CMD"].value)

    def test_new_safety_protections_trip_and_latch(self) -> None:
        scenarios = (
            ("SIM_HIGH_PRESSURE_FAULT", "HIGH_PRESSURE_TRIP", 5, 1.0),
            ("SIM_HIGH_DISCHARGE_TEMP_FAULT", "HIGH_DISCHARGE_TEMP_TRIP", 8, 10.0),
            ("SIM_ANTI_FREEZE_FAULT", "ANTI_FREEZE_TRIP", 4, 15.0),
            ("SIM_SENSOR_FAULT", "SENSOR_FAULT_ALARM", 6, 1.0),
        )
        for fault_tag, trip_tag, scans, dt_s in scenarios:
            with self.subTest(fault=fault_tag):
                model = LogicModel()
                model.signals["AC_RUN_COMMAND"].value = True
                model.execute_scan(1.0)
                model.signals[fault_tag].value = True
                trip_seen = False
                for _ in range(scans):
                    model.execute_scan(dt_s)
                    trip_seen = trip_seen or bool(model.signals[trip_tag].value)
                self.assertTrue(trip_seen)
                self.assertTrue(model.signals["SAFETY_TRIP_LATCHED"].value)
                self.assertFalse(model.signals["AC_RUN_COMMAND"].value)

    def test_filter_reset_requires_valid_running_baseline(self) -> None:
        model = LogicModel()
        filter_latch = next(
            block for block in model.blocks_by_page["Alarms"]
            if block.block_id == "B_F_SR"
        )
        filter_latch.latch.q = True
        model.signals["CLEAN_FILTER_ALARM"].value = True
        model.signals["FILTER_RESET"].value = True
        model.execute_scan(1.0)
        self.assertTrue(model.signals["FILTER_CAPTURE_REJECTED"].value)
        self.assertTrue(model.signals["CLEAN_FILTER_ALARM"].value)

        model.signals["FILTER_RESET"].value = False
        model.signals["AC_RUN_COMMAND"].value = True
        model.execute_scan(1.0)
        model.execute_scan(20.0)
        model.signals["FILTER_RESET"].value = True
        model.execute_scan(1.0)
        self.assertTrue(model.signals["FILTER_CAPTURE_ALLOWED"].value)
        self.assertFalse(model.signals["CLEAN_FILTER_ALARM"].value)
        high_baseline = float(model.signals["BASELINE_FAN_POWER_HIGH"].value)
        self.assertAlmostEqual(
            float(model.signals["BASELINE_FAN_POWER_LOW"].value),
            high_baseline * 40.0 / 90.0,
        )
        self.assertAlmostEqual(
            float(model.signals["BASELINE_FAN_POWER_MEDIUM"].value),
            high_baseline * 65.0 / 90.0,
        )

    def test_filter_reset_accepts_low_speed_and_normalizes_baselines(self) -> None:
        model = LogicModel()
        original_delta_t_baseline = float(
            model.signals["BASELINE_DELTA_T"].value
        )
        model.signals["NORMAL_FAN"].value = "LOW"
        model.signals["AC_RUN_COMMAND"].value = True
        model.execute_scan(1.0)
        model.execute_scan(20.0)
        self.assertEqual(model.signals["ACTUAL_FAN_SPEED"].value, "LOW")
        self.assertFalse(model.signals["FAN_MAX"].value)

        model.signals["FILTER_RESET"].value = True
        model.execute_scan(1.0)

        self.assertTrue(model.signals["FILTER_CAPTURE_ALLOWED"].value)
        captured_low = float(model.signals["FAN_POWER"].value)
        normalized_high = captured_low * 90.0 / 40.0
        self.assertAlmostEqual(
            float(model.signals["BASELINE_FAN_POWER_LOW"].value),
            captured_low,
        )
        self.assertAlmostEqual(
            float(model.signals["BASELINE_FAN_POWER_MEDIUM"].value),
            normalized_high * 65.0 / 90.0,
        )
        self.assertAlmostEqual(
            float(model.signals["BASELINE_FAN_POWER_HIGH"].value),
            normalized_high,
        )
        self.assertEqual(
            float(model.signals["BASELINE_DELTA_T"].value),
            original_delta_t_baseline,
        )


class ValidationTests(unittest.TestCase):
    def test_boolean_is_strict(self) -> None:
        self.assertTrue(parse_typed_value("yes", DataType.BOOL))
        self.assertFalse(parse_typed_value("off", DataType.BOOL))
        with self.assertRaises(ValueError):
            parse_typed_value("ture", DataType.BOOL)

    def test_signal_range(self) -> None:
        self.assertEqual(validate_signal_value("HUMIDITY", 50.0), 50.0)
        with self.assertRaises(ValueError):
            validate_signal_value("HUMIDITY", 101.0)


class EngineAndStorageTests(unittest.TestCase):
    def test_move_block_preserves_value_and_type(self) -> None:
        model = LogicModel()
        model.ensure_signal("MOVE_SOURCE", DataType.TEXT, "AUTO").value = "COOLING"
        block = model.add_user_block(
            "Test", BlockKind.MOVE, 100, 100, ["MOVE_SOURCE"], "MOVE_DEST",
        )
        model._evaluate_block(block, 0.0)
        self.assertEqual(model.signals["MOVE_DEST"].value, "COOLING")
        self.assertEqual(model.signals["MOVE_DEST"].data_type, DataType.TEXT)

    def test_duplicate_input_producer_is_rejected(self) -> None:
        model = LogicModel()
        model.add_user_block("Test", BlockKind.INPUT, 10, 10, [], "SAME_TAG")
        with self.assertRaisesRegex(ValueError, "FLAG reference"):
            model.add_user_block("Test", BlockKind.INPUT, 30, 30, [], "SAME_TAG")

    def test_div_accepts_constant_or_tag_divisor(self) -> None:
        model = LogicModel()
        model.ensure_signal("A", DataType.REAL, 8.0).value = 8.0
        model.ensure_signal("B", DataType.REAL, 4.0).value = 4.0
        constant = model.add_user_block(
            "Test", BlockKind.DIV, 0, 0, ["A"], "HALF", parameter=2.0,
        )
        tagged = model.add_user_block(
            "Test", BlockKind.DIV, 0, 0, ["A", "B"], "QUOTIENT",
        )
        model._evaluate_block(constant, 0.0)
        model._evaluate_block(tagged, 0.0)
        self.assertEqual(model.signals["HALF"].value, 4.0)
        self.assertEqual(model.signals["QUOTIENT"].value, 2.0)
        with self.assertRaisesRegex(ValueError, "numeric parameter"):
            model.add_user_block("Test", BlockKind.DIV, 0, 0, ["A"], "BAD_DIV")

    def test_block_rejects_wrong_input_and_output_types(self) -> None:
        model = LogicModel()
        model.ensure_signal("TEXT_INPUT", DataType.TEXT, "AUTO")
        model.ensure_signal("BOOL_OUTPUT", DataType.BOOL, False)
        with self.assertRaisesRegex(ValueError, "requires REAL"):
            model.add_user_block(
                "Test", BlockKind.ADD, 0, 0,
                ["TEXT_INPUT", "TEXT_INPUT"], "SUM",
            )
        with self.assertRaisesRegex(ValueError, "produces TEXT"):
            model.add_user_block(
                "Test", BlockKind.MOVE, 0, 0,
                ["TEXT_INPUT"], "BOOL_OUTPUT",
            )

    def test_FLAG_requires_existing_source(self) -> None:
        model = LogicModel()
        with self.assertRaisesRegex(ValueError, "does not exist"):
            model.add_user_block(
                "Test", BlockKind.FLAG, 0, 0, [], parameter="MISSING",
            )

    def test_explicit_FLAG_is_selectable_and_has_its_own_address(self) -> None:
        from app_gui import FBDApp
        model = LogicModel()
        source = model.ensure_signal("LOGIC_ENABLE", DataType.BOOL, False)
        flag = model.add_user_block(
            "Test", BlockKind.FLAG, 0, 0, [], parameter="LOGIC_ENABLE",
        )
        self.assertIn(flag.output, model.signals)
        self.assertIn(flag.output, FBDApp._available_signal_names(type("App", (), {"model": model})()))
        self.assertNotEqual(model.signal_address(flag.output), source.address)
        model.signals["LOGIC_ENABLE"].value = True
        model._evaluate_block(flag, 0.0)
        self.assertTrue(model.signals[flag.output].value)

    def test_embedded_layout_contains_all_current_blocks(self) -> None:
        from embedded_layout import EMBEDDED_LAYOUT
        model = LogicModel()
        embedded_ids = {
            (page, block["block_id"])
            for page, blocks in EMBEDDED_LAYOUT["pages"].items()
            for block in blocks
        }
        model_ids = {
            (page, block.block_id)
            for page, blocks in model.blocks_by_page.items()
            for block in blocks
        }
        # The embedded layout may retain obsolete generated-reference entries;
        # every current explicit block must still have a saved position.
        self.assertTrue(model_ids.issubset(embedded_ids))

    def test_embedded_FLAGs_do_not_overlap_other_blocks(self) -> None:
        from embedded_layout import EMBEDDED_LAYOUT
        model = LogicModel()
        for page, saved_blocks in EMBEDDED_LAYOUT["pages"].items():
            existing = {
                block.block_id: block
                for block in model.blocks_by_page.get(page, [])
            }
            for saved in saved_blocks:
                block = existing.get(saved.get("block_id"))
                if block is None:
                    continue
                for key in ("x", "y", "w", "h"):
                    setattr(block, key, int(saved.get(key, getattr(block, key))))

        for page, blocks in model.blocks_by_page.items():
            for index, first in enumerate(blocks):
                for second in blocks[index + 1:]:
                    if (
                        first.kind != BlockKind.FLAG
                        and second.kind != BlockKind.FLAG
                    ):
                        continue
                    overlap = (
                        first.x < second.x + second.w
                        and first.x + first.w > second.x
                        and first.y < second.y + second.h
                        and first.y + first.h > second.y
                    )
                    self.assertFalse(
                        overlap,
                        f"{page}: {first.block_id} overlaps {second.block_id}",
                    )

    def test_frontend_physical_sensor_inventory_is_complete(self) -> None:
        from hvac_frontend import HVACFrontend
        asset_dir = Path(__file__).resolve().parents[1] / "assets" / "hvac"
        for filename in HVACFrontend.SCENE_ASSETS.values():
            payload = (asset_dir / filename).read_bytes()
            self.assertEqual(payload[:8], b"\x89PNG\r\n\x1a\n")
        expected = {
            "room": {
                "ROOM_TEMP", "HUMIDITY", "PRESENCE",
                "DOOR_OPEN", "WINDOW_OPEN",
            },
            "indoor": {
                "RETURN_AIR_TEMP", "SUPPLY_AIR_TEMP", "HUMIDITY",
                "FAN_CURRENT", "DRAIN_LEVEL_HIGH",
            },
            "outdoor": {
                "SUCTION_PRESSURE", "DISCHARGE_PRESSURE",
                "SUCTION_TEMP", "DISCHARGE_TEMP", "CURRENT",
            },
        }
        reserved_panels = {
            "room": (
                (18, 18, 840, 126),
                (990, 152, 1142, 188),
                (530, 387, 675, 555),
                (24, 775, 96, 888),
            ),
            "indoor": (
                (28, 25, 205, 82),
            ),
            "outdoor": (
                (28, 25, 205, 82),
            ),
        }
        model = LogicModel()
        for scene, required_signals in expected.items():
            sensors = HVACFrontend.SENSOR_LAYOUTS[scene]
            displayed = {str(sensor["signal_name"]) for sensor in sensors}
            self.assertEqual(displayed, required_signals)
            self.assertTrue(displayed.issubset(model.signals))

            for index, first in enumerate(sensors):
                x1, y1, x2, y2 = first["coordinates"]
                self.assertLess(x1, x2)
                self.assertLess(y1, y2)
                for a1, b1, a2, b2 in reserved_panels[scene]:
                    overlap = x1 < a2 and x2 > a1 and y1 < b2 and y2 > b1
                    self.assertFalse(
                        overlap,
                        f"{scene} sensor card overlaps a control/status panel",
                    )
                for second in sensors[index + 1:]:
                    a1, b1, a2, b2 = second["coordinates"]
                    overlap = x1 < a2 and x2 > a1 and y1 < b2 and y2 > b1
                    self.assertFalse(overlap, f"{scene} sensor cards overlap")

    def test_mobile_app_has_controls_readings_settings_and_phone_asset(self) -> None:
        from mobile_app import SmartACMobileApp
        from tariffs import TARIFF_PROFILES
        model = LogicModel()
        self.assertTrue(set(SmartACMobileApp.SENSOR_SIGNALS).issubset(model.signals))
        self.assertEqual(SmartACMobileApp.SAFETY_SETTINGS, ())
        all_profiles = {
            profile
            for config in SmartACMobileApp.COUNTRY_CONFIG.values()
            for profile in config["profiles"]
        }
        for country, config in SmartACMobileApp.COUNTRY_CONFIG.items():
            self.assertEqual(
                SmartACMobileApp._currency_for_country(country),
                config["currency"],
            )
            self.assertTrue(set(config["profiles"]).issubset(TARIFF_PROFILES))
        self.assertNotIn("Custom Flat Rate", all_profiles)
        self.assertEqual(
            set(SmartACMobileApp.LOCATION_CHOICES),
            {"HOME", "IN ZONE", "AWAY"},
        )
        self.assertEqual(
            SmartACMobileApp._power_button_presentation(False)[0],
            "POWER ON",
        )
        self.assertEqual(
            SmartACMobileApp._power_button_presentation(True)[0],
            "POWER OFF",
        )

        phone = Path(__file__).resolve().parents[1] / "assets" / "hvac" / "smartphone.png"
        payload = phone.read_bytes()
        self.assertEqual(payload[:8], b"\x89PNG\r\n\x1a\n")
        # PNG IHDR color type 6 means the launcher carries an alpha channel.
        self.assertEqual(payload[25], 6)

    def test_direct_fanout_does_not_create_floating_FLAGs(self) -> None:
        model = LogicModel()
        generated = [
            block for blocks in model.blocks_by_page.values() for block in blocks
            if block.kind == BlockKind.FLAG and not block.user_created
        ]
        self.assertEqual(generated, [])

    def test_each_input_tag_has_only_one_direct_connection(self) -> None:
        model = LogicModel()
        for page, blocks in model.blocks_by_page.items():
            for source in (block for block in blocks if block.kind == BlockKind.INPUT):
                uses = [
                    (consumer.block_id, index)
                    for consumer in blocks
                    for index, name in enumerate(consumer.inputs)
                    if name == source.output
                ]
                self.assertLessEqual(
                    len(uses), 1,
                    f"{page}/{source.title} has multiple direct connections: {uses}",
                )

    def test_second_direct_input_connection_requires_FLAG(self) -> None:
        model = LogicModel()
        source = next(
            block for block in model.blocks_by_page["Calculations"]
            if block.block_id == "IN_FAN_POWER"
        )
        destination = next(
            block for block in model.blocks_by_page["Calculations"]
            if block.block_id == "B_TOTAL_DIFF"
        )
        with self.assertRaisesRegex(ValueError, "Create a FLAG"):
            model.connect_blocks(
                "Calculations", source.block_id, destination.block_id, 0,
            )

    def test_complete_visual_FLAGs_survive_rebuild(self) -> None:
        model = LogicModel()
        expected = {
            block.block_id
            for blocks in model.blocks_by_page.values()
            for block in blocks
            if block.kind == BlockKind.FLAG and block.protected
        }
        self.assertGreaterEqual(len(expected), 40)
        model.rebuild_generated_references()
        actual = {
            block.block_id
            for blocks in model.blocks_by_page.values()
            for block in blocks
            if block.kind == BlockKind.FLAG and block.protected
        }
        self.assertEqual(actual, expected)

    def test_every_logic_input_has_a_local_visible_source(self) -> None:
        model = LogicModel()
        for page, blocks in model.blocks_by_page.items():
            producers = {block.output for block in blocks if block.output}
            for block in blocks:
                if block.kind == BlockKind.INPUT:
                    continue
                for signal_name in block.inputs:
                    self.assertIn(signal_name, model.signals)
                    self.assertIn(
                        signal_name,
                        producers,
                        f"{page}/{block.block_id} has no local source for {signal_name}",
                    )

    def test_every_visible_output_terminal_has_at_most_one_wire(self) -> None:
        model = LogicModel()
        for page, blocks in model.blocks_by_page.items():
            producers = {block.output: block for block in blocks if block.output}
            uses: dict[str, list[tuple[str, int]]] = {}
            for block in blocks:
                for index, signal_name in enumerate(block.inputs):
                    uses.setdefault(signal_name, []).append((block.block_id, index))
            for signal_name, consumers in uses.items():
                if signal_name in producers:
                    self.assertLessEqual(
                        len(consumers),
                        1,
                        f"{page}/{producers[signal_name].block_id} fans out to {consumers}",
                    )

    def test_FLAG_dependencies_are_ordered_in_the_same_scan(self) -> None:
        model = LogicModel()
        for page, blocks in model.blocks_by_page.items():
            order = model.evaluation_order(page)
            positions = {block.block_id: index for index, block in enumerate(order)}
            producers = {block.output: block for block in blocks if block.output}
            for block in blocks:
                dependency_signals = list(block.inputs)
                if block.kind == BlockKind.FLAG and block.parameter:
                    dependency_signals.append(str(block.parameter))
                for signal_name in dependency_signals:
                    producer = producers.get(signal_name)
                    if producer is not None and producer is not block:
                        self.assertLess(
                            positions[producer.block_id],
                            positions[block.block_id],
                            f"{page}: {producer.block_id} must run before {block.block_id}",
                        )
        self.assertEqual(model.execution_warnings, [])

    def test_connect_and_disconnect_block_input(self) -> None:
        model = LogicModel()
        fan_diff = next(
            block for block in model.blocks_by_page["Calculations"]
            if block.block_id == "B_FAN_DIFF"
        )
        fan_diff.display_inputs = list(reversed(fan_diff.inputs))
        original_display_order = list(fan_diff.display_inputs)
        original_positions = {
            block.block_id: (block.x, block.y, block.w, block.h)
            for block in model.blocks_by_page["Calculations"]
        }
        model.connect_blocks("Calculations", "B_DT", "B_FAN_DIFF", 0)
        self.assertEqual(fan_diff.inputs[0], "DELTA_T")
        self.assertEqual(fan_diff.display_inputs[0], original_display_order[0])
        self.assertEqual(fan_diff.display_inputs[1], "DELTA_T")
        old = model.disconnect_block_input("Calculations", "B_FAN_DIFF", 0)
        self.assertEqual(old, "DELTA_T")
        self.assertTrue(fan_diff.inputs[0].startswith(model.UNCONNECTED_PREFIX))
        self.assertEqual(
            original_positions,
            {
                block.block_id: (block.x, block.y, block.w, block.h)
                for block in model.blocks_by_page["Calculations"]
            },
        )

    def test_magnetic_coordinate_prefers_nearby_alignment(self) -> None:
        from app_gui import FBDApp
        self.assertEqual(FBDApp._magnet_coordinate(98.0, [100.0]), 100.0)
        self.assertEqual(FBDApp._magnet_coordinate(84.0, [100.0]), 80.0)
        self.assertEqual(FBDApp.WIRE_OFF, "#d32f2f")
        self.assertEqual(FBDApp.WIRE_ON, "#1b9e3e")
        self.assertNotEqual(FBDApp.WIRE_ANALOG, FBDApp.WIRE_OFF)
        self.assertNotEqual(FBDApp.WIRE_ANALOG, FBDApp.WIRE_ON)

    def test_marquee_selection_geometry(self) -> None:
        from app_gui import FBDApp
        inside = FBDBlock("inside", BlockKind.ADD, "ADD", 20, 20, w=50, h=40)
        partial = FBDBlock("partial", BlockKind.ADD, "ADD", 90, 90, w=30, h=30)
        selected = FBDApp._blocks_inside_rectangle([inside, partial], (100, 100), (10, 10))
        self.assertEqual(selected, [inside])

    def test_tag_blocks_have_one_standard_size(self) -> None:
        for kind in (BlockKind.INPUT, BlockKind.OUTPUT, BlockKind.FLAG):
            block = FBDBlock("tag", kind, "TAG", 0, 0, w=999, h=999)
            self.assertEqual((block.w, block.h), (TAG_BLOCK_WIDTH, TAG_BLOCK_HEIGHT))

    def test_dependency_order(self) -> None:
        model = LogicModel()
        model.blocks_by_page["Test"] = [
            FBDBlock("second", BlockKind.MUL, "MUL", 0, 0, inputs=["MID", "B"], output="OUT"),
            FBDBlock("first", BlockKind.ADD, "ADD", 0, 0, inputs=["A", "B"], output="MID"),
        ]
        model.ensure_signal("A", DataType.REAL, 2.0).value = 2.0
        model.ensure_signal("B", DataType.REAL, 3.0).value = 3.0
        model.execute_scan(0.0)
        self.assertEqual(model.signals["OUT"].value, 15.0)

    def test_atomic_save_and_backup(self) -> None:
        model = LogicModel()
        payload = {"logic_definition": model.export_definition(), "pages": {}, "version": 4}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "project.json"
            self.assertIsNone(save_project_atomic(path, payload))
            backup = save_project_atomic(path, payload)
            self.assertIsNotNone(backup)
            self.assertTrue(backup.exists())
            self.assertEqual(load_project(path)["version"], 4)

    def test_old_project_is_upgraded_with_split_ac_signals(self) -> None:
        model = LogicModel()
        payload = model.export_definition()
        payload["signals"] = [
            signal for signal in payload["signals"]
            if signal["name"] not in {
                "COOLING_DEMAND", "COMPRESSOR_LOCKOUT", "OUTDOOR_TEMP",
                "THERMOSTAT_DIFFERENTIAL", "COMPRESSOR_MIN_ON_S",
                "COMPRESSOR_MIN_OFF_S", "COMPRESSOR_RUNTIME_S",
                "COMPRESSOR_OFFTIME_S",
            }
        ]
        restored = LogicModel()
        restored.import_definition(payload)
        restored.execute_scan(0.01)
        self.assertIn("COOLING_DEMAND", restored.signals)
        self.assertIn("COMPRESSOR_LOCKOUT", restored.signals)
        self.assertIn("OUTDOOR_TEMP", restored.signals)
        trip_latch = next(
            block for block in restored.blocks_by_page["Trips"]
            if block.block_id == "B_SAFETY_TRIP_LATCH"
        )
        mode_select = next(
            block for block in restored.blocks_by_page["Modes"]
            if block.block_id == "B_MODE_SELECT"
        )
        self.assertIn("SAFETY_RESET", trip_latch.inputs)
        self.assertNotIn("ALARM_RESET", trip_latch.inputs)
        self.assertIn(
            "WATER_TRIP",
            [restored.display_signal_name(name) for name in mode_select.inputs],
        )
        self.assertFalse(restored.signals["AC_RUN_COMMAND"].value)

    def test_cannot_delete_a_block_with_live_consumers(self) -> None:
        model = LogicModel()
        with self.assertRaisesRegex(ValueError, "still used"):
            model.delete_block("Calculations", "B_DT")

    def test_readings_export_is_valid_xlsx(self) -> None:
        readings = [
            {"PROGRAM_TIME": "00:00:00", "PROGRAM_TIME_S": 0.0, "ROOM_TEMP": 27.0, "HVAC_RUNNING": True},
            {"PROGRAM_TIME": "00:05:00", "PROGRAM_TIME_S": 300.0, "ROOM_TEMP": 26.9, "HVAC_RUNNING": True},
        ]
        metadata = [
            {"address": 1, "name": "ROOM_TEMP", "data_type": "REAL", "unit": "°C"},
            {"address": 2, "name": "HVAC_RUNNING", "data_type": "BOOL", "unit": ""},
        ]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "readings.xlsx"
            export_readings_xlsx(path, readings, metadata)
            with ZipFile(path) as workbook:
                self.assertIn("xl/worksheets/sheet1.xml", workbook.namelist())
                readings_xml = workbook.read("xl/worksheets/sheet1.xml")
                ElementTree.fromstring(readings_xml)
                self.assertIn(b"PROGRAM_TIME", readings_xml)
                self.assertNotIn(b"RECORDED_AT", readings_xml)
                ElementTree.fromstring(workbook.read("xl/workbook.xml"))

    def test_event_log_keeps_readings_and_trends(self) -> None:
        log = EventLog()
        log.capture_trend({"ROOM_TEMP": 27.0})
        log.capture_readings({"PROGRAM_TIME": "00:00:01", "PROGRAM_TIME_S": 1.0, "ROOM_TEMP": 27.0})
        self.assertEqual(len(log.trends), 1)
        self.assertEqual(log.readings[0]["ROOM_TEMP"], 27.0)

    def test_alarm_trip_history_keeps_last_20_and_persists(self) -> None:
        with TemporaryDirectory() as folder:
            history_file = Path(folder) / "alarm_trip_history.json"
            log = EventLog(
                alarm_history_limit=20,
                history_file=history_file,
            )
            for index in range(25):
                name = f"TEST_TRIP_{index}"
                log.capture_alarms(
                    {name: True},
                    program_time_s=index * 10.0,
                    reasons={name: f"Measured cause {index}"},
                    labels={name: f"Test Trip {index}"},
                    categories={name: "TRIP"},
                )
            self.assertEqual(len(log.alarm_history), 20)
            self.assertEqual(log.alarm_history[0].signal_name, "TEST_TRIP_5")
            self.assertEqual(log.alarm_history[-1].program_time, "00:04:00")
            self.assertEqual(log.alarm_history[-1].reason, "Measured cause 24")
            self.assertTrue(history_file.exists())

            restored = EventLog(
                alarm_history_limit=20,
                history_file=history_file,
            )
            self.assertEqual(list(restored.alarm_history), list(log.alarm_history))

    def test_alarm_history_records_transitions_without_scan_duplicates(self) -> None:
        log = EventLog(alarm_history_limit=20)
        values = {"LOW_PRESSURE_TRIP": True}
        details = {"LOW_PRESSURE_TRIP": "Pressure 50 psig; limit 80 psig"}
        log.capture_alarms(values, 30.0, details)
        log.capture_alarms(values, 31.0, details)
        self.assertEqual(len(log.alarm_history), 1)
        self.assertEqual(log.alarm_history[0].state, "ACTIVE")
        log.capture_alarms(
            {"LOW_PRESSURE_TRIP": False},
            45.0,
            {"LOW_PRESSURE_TRIP": "Pressure returned to normal"},
        )
        self.assertEqual(len(log.alarm_history), 2)
        self.assertEqual(log.alarm_history[-1].state, "CLEARED")
        self.assertEqual(log.alarm_history[-1].program_time, "00:00:45")

    def test_five_minute_historian_interval(self) -> None:
        from app_gui import FBDApp
        app = FBDApp.__new__(FBDApp)
        app.model = LogicModel()
        app.event_log = EventLog()
        app.reading_interval_sim_s = 300.0
        app.last_reading_simulated_s = None
        app.next_reading_simulated_s = 0.0
        app.simulated_elapsed_s = 0.0
        app._capture_monitoring()
        self.assertEqual(len(app.event_log.readings), 1)
        app.simulated_elapsed_s = 299.0
        app._capture_monitoring()
        self.assertEqual(len(app.event_log.readings), 1)
        app.simulated_elapsed_s = 300.0
        app._capture_monitoring()
        self.assertEqual(len(app.event_log.readings), 2)
        self.assertEqual(app.event_log.readings[1]["PROGRAM_TIME"], "00:05:00")

    def test_historian_preserves_crossed_program_time_boundaries(self) -> None:
        from app_gui import FBDApp
        app = FBDApp.__new__(FBDApp)
        app.model = LogicModel()
        app.event_log = EventLog()
        app.reading_interval_sim_s = 300.0
        app.last_reading_simulated_s = None
        app.next_reading_simulated_s = 0.0
        app.simulated_elapsed_s = 901.0
        app._capture_monitoring()
        self.assertEqual(
            [row["PROGRAM_TIME"] for row in app.event_log.readings],
            ["00:00:00", "00:05:00", "00:10:00", "00:15:00"],
        )

    def test_program_clock_uses_cumulative_simulation_time(self) -> None:
        from app_gui import FBDApp
        self.assertEqual(FBDApp._format_program_clock(0.0), "00:00:00")
        self.assertEqual(FBDApp._format_program_clock(3723.9), "01:02:03")
        self.assertEqual(FBDApp._format_program_clock(90061.0), "25:01:01")


if __name__ == "__main__":
    unittest.main()
