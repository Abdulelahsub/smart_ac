"""Smart AC signals, pages, calculations, alarms, and operating modes."""

from __future__ import annotations

from copy import deepcopy
from math import atan, isfinite, sqrt
from typing import Any, Optional

from function_blocks import (
    BlockKind,
    DataType,
    FBDBlock,
    LatchState,
    Signal,
    TimerState,
    Wire,
)
from r410a_pt import saturation_temp_r410a_psig
from refrigerant_level import classify_level, estimate_level_percent
from tariffs import (
    TARIFF_PROFILES as AVAILABLE_TARIFF_PROFILES,
    tariff_increment_cost,
)

class LogicModel:
    UNCONNECTED_PREFIX = "__UNCONNECTED__"
    TARIFF_PROFILES = AVAILABLE_TARIFF_PROFILES
    FORMULA_LIBRARY = {
        "tariff_cost": "B_TARIFF_COST",
        "refrigerant_level": "B_REF_LEVEL",
        "refrigerant_status": "B_REF_STATUS",
        "wet_bulb": "B_WB",
        "fan_change_percent": "B_FAN_PCT",
        "total_change_percent": "B_TOTAL_PCT",
        "delta_t_change_percent": "B_DT_PCT",
        "filter_condition": "B_FILTER",
        "filter_capture_allowed": "B_FILTER_CAPTURE_ALLOWED",
        "filter_capture_rejected": "B_FILTER_CAPTURE_REJECTED",
        "sensor_fault": "B_SENSOR_FAULT",
        "pt_valid": "B_PT_VALID",
        "mode_setpoint": "B_MODE_SP",
        "mode_fan": "B_MODE_FAN",
        "mode_ac": "B_MODE_AC",
        "mode_enable": "B_MODE_ENABLE",
    }

    # Temporary aliases used by the short-lived partial fan-out migration.
    # They are canonicalized once, then replaced by the complete, stable FLAG
    # network used by the approved project layout.
    PARTIAL_FANOUT_ALIASES = {
        "FLAG_CALC_FAN_POWER_PCT": "FAN_POWER",
        "FLAG_CALC_BASELINE_FAN_POWER_PCT": "BASELINE_FAN_POWER",
        "FLAG_CALC_BASELINE_TOTAL_POWER_PCT": "BASELINE_TOTAL_POWER_W",
        "FLAG_CALC_BASELINE_DELTA_T_PCT": "BASELINE_DELTA_T",
        "FLAG_ALM_FILTER_RESET_FAN": "FILTER_RESET",
        "FLAG_ALM_FILTER_RESET_SR": "FILTER_RESET",
        "FLAG_TRIP_DRAIN_LEVEL_OR": "DRAIN_LEVEL_HIGH",
        "FLAG_PERM_SAFETY_LATCH_RESTART": "SAFETY_TRIP_LATCHED",
        "FLAG_MODE_LOGIC_BYPASS_SELECT": "LOGIC_BYPASS",
        "FLAG_MODE_PRESENCE_SELECT": "PRESENCE",
    }

    def __init__(self) -> None:
        self.signals: dict[str, Signal] = {}
        self.blocks_by_page: dict[str, list[FBDBlock]] = {}
        self.wires_by_page: dict[str, list[Wire]] = {}
        self.energy_kwh = 0.0
        self.scan_s = 1.0
        self._next_signal_address = 1
        self._filter_reset_previous = False
        self._filter_capture_pulse = False
        self.execution_warnings: list[str] = []
        self._compressor_on_elapsed_s = 120.0
        self._compressor_off_elapsed_s = 180.0
        self._low_pressure_trip_elapsed_s = 0.0
        self._overcurrent_trip_elapsed_s = 0.0

        # Maps local tag-reference aliases to their canonical source tags.
        # Example: REF_ALM_DELTA_T -> DELTA_T
        self.FLAG_source_by_alias: dict[str, str] = {}

        self._build_signals()
        self._build_pages()
        self._install_complete_visual_references()
        self._initialize_display_inputs()

    def _allocate_signal_address(self) -> int:
        """Return the next unused positive tag address."""
        used = {
            int(signal.address)
            for signal in self.signals.values()
            if int(signal.address) > 0
        }
        while self._next_signal_address in used:
            self._next_signal_address += 1

        address = self._next_signal_address
        self._next_signal_address += 1
        return address

    def signal_address(self, name: str) -> int:
        """Return a signal's own address; FLAG outputs are real selectable aliases."""
        signal = self.signals.get(name)
        if signal is None:
            signal = self.signals.get(self.display_signal_name(name))
        return int(signal.address) if signal is not None else 0

    def sig(
        self,
        name: str,
        data_type: DataType,
        value: Any,
        unit: str = "",
    ) -> None:
        self.signals[name] = Signal(
            name=name,
            data_type=data_type,
            value=value,
            unit=unit,
            address=self._allocate_signal_address(),
        )

    def _build_signals(self) -> None:
        # Analog inputs
        # Air-side names describe the physical measurement location.
        self.sig("RETURN_AIR_TEMP", DataType.REAL, 26.0, "°C")
        self.sig("SUPPLY_AIR_TEMP", DataType.REAL, 16.0, "°C")
        self.sig("SUCTION_PRESSURE", DataType.REAL, 120.7, "psig")
        self.sig("DISCHARGE_PRESSURE", DataType.REAL, 340.0, "psig")
        self.sig("SUCTION_TEMP", DataType.REAL, 12.0, "°C")
        self.sig("ROOM_TEMP", DataType.REAL, 27.0, "°C")
        self.sig("HUMIDITY", DataType.REAL, 55.0, "%")
        self.sig("CURRENT", DataType.REAL, 8.0, "A")
        self.sig("MAX_CURRENT_LIMIT", DataType.REAL, 15.0, "A")
        self.sig("VOLTAGE", DataType.REAL, 230.0, "V")
        self.sig("POWER_FACTOR", DataType.REAL, 0.95)
        self.sig("TARIFF_PROFILE", DataType.TEXT, "Saudi Residential")
        self.sig("MONTHLY_BASE_KWH", DataType.REAL, 0.0, "kWh")
        self.sig("CUSTOM_TARIFF_RATE", DataType.REAL, 0.18, "SAR/kWh")
        self.sig("TARGET_SH", DataType.REAL, 7.0, "°C")
        self.sig("LOW_PRESSURE_TRIP_LIMIT", DataType.REAL, 80.0, "psig")
        self.sig("HIGH_PRESSURE_TRIP_LIMIT", DataType.REAL, 500.0, "psig")
        self.sig("HIGH_DISCHARGE_TEMP_TRIP_LIMIT", DataType.REAL, 105.0, "°C")
        self.sig("ANTI_FREEZE_TRIP_LIMIT", DataType.REAL, 5.0, "°C")
        self.sig("REFRIG_LEVEL_SENSITIVITY", DataType.REAL, 5.0, "%/°C")
        self.sig("FAN_POWER", DataType.REAL, 90.0, "W")
        self.sig("BASELINE_FAN_POWER", DataType.REAL, 90.0, "W")
        self.sig("BASELINE_FAN_POWER_LOW", DataType.REAL, 40.0, "W")
        self.sig("BASELINE_FAN_POWER_MEDIUM", DataType.REAL, 65.0, "W")
        self.sig("BASELINE_FAN_POWER_HIGH", DataType.REAL, 90.0, "W")
        self.sig("FILTER_LIFE_REFERENCE_W", DataType.REAL, 90.0, "W")
        self.sig("BASELINE_DELTA_T", DataType.REAL, 10.0, "°C")
        self.sig("BASELINE_TOTAL_POWER_W", DataType.REAL, 1748.0, "W")
        self.sig("NORMAL_SETPOINT", DataType.REAL, 22.0, "°C")
        self.sig("NORMAL_FAN", DataType.TEXT, "AUTO")
        self.sig("NORMAL_MODE", DataType.TEXT, "COOLING")
        self.sig("OUTDOOR_TEMP", DataType.REAL, 35.0, "°C")
        self.sig("DISCHARGE_TEMP", DataType.REAL, 37.0, "°C")
        self.sig("THERMOSTAT_DIFFERENTIAL", DataType.REAL, 0.5, "°C")
        self.sig("COMPRESSOR_MIN_ON_S", DataType.REAL, 120.0, "s")
        self.sig("COMPRESSOR_MIN_OFF_S", DataType.REAL, 180.0, "s")

        # Digital inputs
        for name, value in {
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
            # A start command must always be issued explicitly by the operator.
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
        }.items():
            self.sig(name, DataType.BOOL, value)

        # Calculated
        for name in [
            "DELTA_T", "KW", "KWH", "COST", "SAT_TEMP", "SUPERHEAT",
            "SH_DEVIATION", "WET_BULB", "REFRIG_LEVEL_EST_PCT",
            "TOTAL_POWER_W", "FAN_POWER_DIFF_W", "FAN_POWER_CHANGE_PCT",
            "TOTAL_POWER_DIFF_W", "TOTAL_POWER_CHANGE_PCT",
            "DELTA_T_DIFF_C", "DELTA_T_CHANGE_PCT", "FAN_CURRENT"
        ]:
            self.sig(name, DataType.REAL, 0.0)
        self.sig("FILTER_LIFE_PCT", DataType.REAL, 100.0, "%")

        self.signals["COST"].unit = "SAR"
        self.signals["REFRIG_LEVEL_EST_PCT"].unit = "%"
        self.signals["TOTAL_POWER_W"].unit = "W"
        self.signals["FAN_POWER_DIFF_W"].unit = "W"
        self.signals["FAN_POWER_CHANGE_PCT"].unit = "%"
        self.signals["TOTAL_POWER_DIFF_W"].unit = "W"
        self.signals["TOTAL_POWER_CHANGE_PCT"].unit = "%"
        self.signals["DELTA_T_DIFF_C"].unit = "°C"
        self.signals["DELTA_T_CHANGE_PCT"].unit = "%"
        self.signals["FAN_CURRENT"].unit = "A"
        self.signals["FILTER_LIFE_PCT"].unit = "%"
        for name, unit in {
            "DELTA_T": "°C",
            "KW": "kW",
            "KWH": "kWh",
            "SAT_TEMP": "°C",
            "SUPERHEAT": "°C",
            "SH_DEVIATION": "°C",
            "WET_BULB": "°C",
        }.items():
            self.signals[name].unit = unit
        self.sig("REFRIG_LEVEL_STATUS", DataType.TEXT, "NOT VALID")

        for name, value in {
            "SAT_TEMP_VALID": True,
            "REFRIG_ESTIMATE_VALID": False,
            "FILTER_CAPTURE_ALLOWED": False,
            "FILTER_CAPTURE_REJECTED": False,
            "FILTER_BASELINE_VALID": True,
            "SENSOR_FAULT_CONDITION": False,
        }.items():
            self.sig(name, DataType.BOOL, value)

        # Status
        for name in [
            "LOW_DELTA_T", "HIGH_SUPERHEAT", "LOW_SUCTION_PRESSURE",
            "HIGH_HUMIDITY", "DOOR_WINDOW_OPEN", "EMPTY_ROOM",
            "FILTER_DEVIATION", "LOW_REFRIG_COND", "DOOR_ALARM_COND",
            "FILTER_ALARM_COND", "SMART_CONTROL_ACTIVE", "WATER_TRIP",
            "HVAC_ENABLE_CMD", "COOLING_DEMAND", "COMPRESSOR_LOCKOUT"
        ]:
            self.sig(name, DataType.BOOL, False)

        # Safety trip and restart-permissive states.
        for name in [
            "FATAL_TRIP", "LOW_PRESSURE_TRIP", "OVERCURRENT_TRIP",
            "HIGH_PRESSURE_TRIP", "HIGH_DISCHARGE_TEMP_TRIP",
            "ANTI_FREEZE_TRIP", "SENSOR_FAULT_ALARM",
            "SAFETY_TRIP_CONDITION", "SAFETY_TRIP_LATCHED",
            "RESTART_REQUIRED", "PERMISSIVE_TO_START",
        ]:
            self.sig(name, DataType.BOOL, False)

        # Alarms
        for name in [
            "LOW_REFRIG_ALARM", "DOOR_WINDOW_ALARM", "CLEAN_FILTER_ALARM",
            "DRAIN_ALARM", "MASTER_ALARM"
        ]:
            self.sig(name, DataType.BOOL, False)

        # Modes / commands
        self.sig("ACTIVE_MODE", DataType.TEXT, "NORMAL_OPERATION")
        self.sig("FINAL_SP", DataType.REAL, 22.0, "°C")
        self.sig("FINAL_FAN", DataType.TEXT, "AUTO")
        self.sig("FINAL_MODE", DataType.TEXT, "COOLING")
        self.sig("COMPRESSOR_RUNTIME_S", DataType.REAL, 120.0, "s")
        self.sig("COMPRESSOR_OFFTIME_S", DataType.REAL, 0.0, "s")
        self.sig("ACTUAL_FAN_SPEED", DataType.TEXT, "OFF")
        self.sig("AC_STATUS_LED", DataType.TEXT, "OFF")
        self._ensure_internal_logic_signals()

    def _add_block(self, page: str, block: FBDBlock) -> None:
        self.blocks_by_page.setdefault(page, []).append(block)

    def _add_wire(self, page: str, source_signal: str, points: list[tuple[int, int]]) -> None:
        self.wires_by_page.setdefault(page, []).append(Wire(source_signal, points))

    def _build_pages(self) -> None:
        self._build_calculation_page()
        self._build_alarm_page()
        self._build_trip_page()
        self._build_permissive_page()
        self._build_mode_page()
        self._build_unit_status_page()

    def _install_complete_visual_references(self) -> None:
        """Build and protect the complete visible FLAG network once."""
        # Undo the incomplete ten-FLAG migration without moving any block.
        for blocks in self.blocks_by_page.values():
            for block in blocks:
                block.inputs = [
                    self.PARTIAL_FANOUT_ALIASES.get(name, name)
                    for name in block.inputs
                ]
                block.display_inputs = [
                    self.PARTIAL_FANOUT_ALIASES.get(name, name)
                    for name in (block.display_inputs or block.inputs)
                ]
            blocks[:] = [
                block for block in blocks
                if block.output not in self.PARTIAL_FANOUT_ALIASES
            ]
        for alias in self.PARTIAL_FANOUT_ALIASES:
            self.signals.pop(alias, None)
            self.FLAG_source_by_alias.pop(alias, None)

        # Add page-local tag readers first, then one FLAG for every additional
        # visible use of a block output.  This is the complete approved FBD
        # topology and guarantees a single wire from every visible terminal.
        self._inject_local_FLAGs()
        self._install_water_trip_mode_reference()
        self._inject_fanout_FLAGs()
        self._arrange_new_FLAGs()
        self.resolve_FLAG_layout_overlaps()

        # These are built-in logic blocks, not disposable generated graphics.
        # Marking them explicit keeps them through save/load and all edits.
        for blocks in self.blocks_by_page.values():
            for block in blocks:
                if block.kind == BlockKind.FLAG:
                    block.user_created = True
                    block.protected = True

    @staticmethod
    def _rectangles_overlap(
        x: int, y: int, w: int, h: int, block: FBDBlock,
    ) -> bool:
        return (
            x < block.x + block.w
            and x + w > block.x
            and y < block.y + block.h
            and y + h > block.y
        )

    def _arrange_new_FLAGs(self) -> None:
        """Place newly generated FLAGs near consumers without any overlap."""
        for blocks in self.blocks_by_page.values():
            new_flags = [
                block for block in blocks
                if block.kind == BlockKind.FLAG and not block.user_created
            ]
            if not new_flags:
                continue
            occupied = [block for block in blocks if block not in new_flags]
            max_right = max((block.x + block.w for block in occupied), default=1200)
            max_bottom = max((block.y + block.h for block in occupied), default=800)

            for flag in new_flags:
                consumer = next(
                    (
                        block for block in blocks
                        if block.kind != BlockKind.FLAG
                        and flag.output in block.inputs
                    ),
                    None,
                )
                if consumer is None:
                    preferred_x, preferred_y = max_right + 30, 40
                else:
                    input_index = consumer.inputs.index(flag.output)
                    preferred_x = consumer.x - flag.w - 25
                    preferred_y = consumer.y + min(input_index, 3) * 18

                x_candidates = [
                    max(10, preferred_x),
                    (
                        consumer.x + consumer.w + 25
                        if consumer is not None else max_right + 30
                    ),
                    max(10, preferred_x - flag.w - 25),
                    max_right + 30,
                ]
                y_offsets = [
                    0, -70, 70, -140, 140, -210, 210,
                    -280, 280, -350, 350, -420, 420,
                ]
                selected: Optional[tuple[int, int]] = None
                for candidate_x in x_candidates:
                    for offset in y_offsets:
                        candidate_y = max(10, preferred_y + offset)
                        if not any(
                            self._rectangles_overlap(
                                candidate_x, candidate_y,
                                flag.w, flag.h, existing,
                            )
                            for existing in occupied
                        ):
                            selected = (candidate_x, candidate_y)
                            break
                    if selected is not None:
                        break

                if selected is None:
                    # Deterministic overflow grid for unusually dense pages.
                    for candidate_y in range(20, max_bottom + 1400, 70):
                        for candidate_x in range(20, max_right + 900, flag.w + 25):
                            if not any(
                                self._rectangles_overlap(
                                    candidate_x, candidate_y,
                                    flag.w, flag.h, existing,
                                )
                                for existing in occupied
                            ):
                                selected = (candidate_x, candidate_y)
                                break
                        if selected is not None:
                            break

                if selected is not None:
                    flag.x, flag.y = selected
                occupied.append(flag)

    def resolve_FLAG_layout_overlaps(self) -> None:
        """Move only colliding FLAGs; never disturb the semantic logic blocks.

        Saved projects can contain a FLAG identifier that belonged to another
        source tag in an older logic version.  Applying that old coordinate to
        the upgraded graph can place a reference on top of a real logic block.
        This final safety pass preserves every non-FLAG coordinate and every
        non-colliding FLAG coordinate, relocating only the conflicting FLAG.
        """
        for blocks in self.blocks_by_page.values():
            flags = [block for block in blocks if block.kind == BlockKind.FLAG]
            occupied = [block for block in blocks if block.kind != BlockKind.FLAG]
            max_right = max((block.x + block.w for block in occupied), default=1200)
            max_bottom = max((block.y + block.h for block in occupied), default=800)

            for flag in flags:
                if not any(
                    self._rectangles_overlap(
                        flag.x, flag.y, flag.w, flag.h, existing,
                    )
                    for existing in occupied
                ):
                    occupied.append(flag)
                    continue

                consumer = next(
                    (
                        block for block in blocks
                        if block.kind != BlockKind.FLAG
                        and flag.output in block.inputs
                    ),
                    None,
                )
                preferred_x = (
                    consumer.x - flag.w - 25
                    if consumer is not None else flag.x
                )
                preferred_y = consumer.y if consumer is not None else flag.y
                x_candidates = [
                    max(10, preferred_x),
                    max(10, flag.x),
                    (
                        consumer.x + consumer.w + 25
                        if consumer is not None else max_right + 30
                    ),
                    max(10, preferred_x - flag.w - 25),
                    max_right + 30,
                ]
                y_offsets = [
                    0, -70, 70, -140, 140, -210, 210,
                    -280, 280, -350, 350, -420, 420,
                    -490, 490, -560, 560,
                ]
                selected: Optional[tuple[int, int]] = None
                for candidate_x in x_candidates:
                    for offset in y_offsets:
                        candidate_y = max(10, preferred_y + offset)
                        if not any(
                            self._rectangles_overlap(
                                candidate_x, candidate_y,
                                flag.w, flag.h, existing,
                            )
                            for existing in occupied
                        ):
                            selected = (candidate_x, candidate_y)
                            break
                    if selected is not None:
                        break

                if selected is None:
                    for candidate_y in range(20, max_bottom + 1800, 70):
                        for candidate_x in range(
                            20, max_right + 1200, flag.w + 25,
                        ):
                            if not any(
                                self._rectangles_overlap(
                                    candidate_x, candidate_y,
                                    flag.w, flag.h, existing,
                                )
                                for existing in occupied
                            ):
                                selected = (candidate_x, candidate_y)
                                break
                        if selected is not None:
                            break

                if selected is not None:
                    flag.x, flag.y = selected
                occupied.append(flag)

    def _install_water_trip_mode_reference(self) -> None:
        """Add the post-layout WATER_TRIP branch without renumbering old FLAGs."""
        page = "Modes"
        alias = "FLAG_MODE_WATER_TRIP_SELECT"
        blocks = self.blocks_by_page.get(page, [])
        destination = next(
            (block for block in blocks if block.block_id == "B_MODE_SELECT"),
            None,
        )
        source = self.signals.get("WATER_TRIP")
        if destination is None or source is None:
            return

        try:
            input_index = destination.inputs.index("WATER_TRIP")
        except ValueError:
            if alias not in destination.inputs:
                return
            input_index = destination.inputs.index(alias)

        flag = next(
            (block for block in blocks if block.block_id == f"B_{alias}"),
            None,
        )
        if flag is None:
            if alias not in self.signals:
                self.signals[alias] = Signal(
                    name=alias,
                    data_type=source.data_type,
                    value=source.value,
                    unit=source.unit,
                    address=self._allocate_signal_address(),
                )
            flag = FBDBlock(
                block_id=f"B_{alias}",
                kind=BlockKind.FLAG,
                title="FLAG",
                x=790,
                y=720,
                output=alias,
                parameter="WATER_TRIP",
                user_created=False,
                protected=True,
            )
            blocks.insert(blocks.index(destination), flag)

        self.FLAG_source_by_alias[alias] = "WATER_TRIP"
        if destination.inputs[input_index] == "WATER_TRIP":
            destination.inputs[input_index] = alias
            display = list(destination.display_inputs or destination.inputs)
            try:
                display[display.index("WATER_TRIP")] = alias
            except ValueError:
                display = list(destination.inputs)
            destination.display_inputs = display

    def _build_calculation_page(self) -> None:
        p = "Calculations"

        # Editable measurements, references, and tariff settings.
        input_names = [
            "RETURN_AIR_TEMP",
            "SUPPLY_AIR_TEMP",
            "SUCTION_PRESSURE",
            "SUCTION_TEMP",
            "ROOM_TEMP",
            "HUMIDITY",
            "CURRENT",
            "VOLTAGE",
            "POWER_FACTOR",
            "FAN_POWER",
            "BASELINE_FAN_POWER",
            "BASELINE_TOTAL_POWER_W",
            "BASELINE_DELTA_T",
            "TARGET_SH",
            "REFRIG_LEVEL_SENSITIVITY",
            "TARIFF_PROFILE",
            "MONTHLY_BASE_KWH",
            "CUSTOM_TARIFF_RATE",
        ]

        y = 80
        for name in input_names:
            self._add_block(
                p,
                FBDBlock(
                    (
                        "IN_IN_AIR_TEMP" if name == "RETURN_AIR_TEMP"
                        else "IN_OUT_AIR_TEMP" if name == "SUPPLY_AIR_TEMP"
                        else f"IN_{name}"
                    ),
                    BlockKind.INPUT,
                    name,
                    40,
                    y,
                    w=185,
                    h=50,
                    output=name,
                    editable=True,
                ),
            )
            y += 62

        blocks = [
            # Air-side temperature difference.
            FBDBlock(
                "B_DT",
                BlockKind.SUB,
                "RETURN - SUPPLY",
                360,
                90,
                inputs=["RETURN_AIR_TEMP", "SUPPLY_AIR_TEMP"],
                output="DELTA_T",
            ),

            # Electrical power: V × A × PF = W, then W / 1000 = kW.
            FBDBlock(
                "B_VA",
                BlockKind.MUL,
                "MUL_REAL",
                360,
                230,
                inputs=["VOLTAGE", "CURRENT"],
                output="_VA",
            ),
            FBDBlock(
                "B_W",
                BlockKind.MUL,
                "MUL_REAL",
                570,
                230,
                inputs=["_VA", "POWER_FACTOR"],
                output="TOTAL_POWER_W",
            ),
            FBDBlock(
                "B_KW",
                BlockKind.DIV,
                "DIV_REAL",
                780,
                230,
                inputs=["TOTAL_POWER_W"],
                output="KW",
                parameter=1000.0,
            ),

            # Refrigeration calculations.
            FBDBlock(
                "B_PT_VALID",
                BlockKind.FORMULA,
                "PT INPUT VALID",
                360,
                340,
                inputs=["SUCTION_PRESSURE"],
                output="SAT_TEMP_VALID",
                w=165,
            ),
            FBDBlock(
                "B_PT",
                BlockKind.PT_LOOKUP,
                "R410A PT LOOKUP",
                360,
                410,
                inputs=["SUCTION_PRESSURE"],
                output="SAT_TEMP",
                w=165,
            ),
            FBDBlock(
                "B_SH",
                BlockKind.SUB,
                "SUB_REAL",
                650,
                410,
                inputs=["SUCTION_TEMP", "SAT_TEMP"],
                output="SUPERHEAT",
            ),
            FBDBlock(
                "B_DEV",
                BlockKind.SUB,
                "SUB_REAL",
                880,
                410,
                inputs=["SUPERHEAT", "TARGET_SH"],
                output="SH_DEVIATION",
            ),
            FBDBlock(
                "B_REF_VALID",
                BlockKind.AND,
                "REFRIG EST. VALID",
                650,
                520,
                inputs=["COMPRESSOR_RUNNING", "SAT_TEMP_VALID"],
                output="REFRIG_ESTIMATE_VALID",
                w=180,
            ),
            FBDBlock(
                "B_REF_LEVEL",
                BlockKind.FORMULA,
                "EST. REFRIG LEVEL",
                880,
                520,
                inputs=[
                    "SH_DEVIATION",
                    "REFRIG_LEVEL_SENSITIVITY",
                    "REFRIG_ESTIMATE_VALID",
                ],
                output="REFRIG_LEVEL_EST_PCT",
                w=190,
                h=76,
            ),
            FBDBlock(
                "B_REF_STATUS",
                BlockKind.FORMULA,
                "REFRIG LEVEL STATUS",
                880,
                620,
                inputs=[
                    "REFRIG_LEVEL_EST_PCT",
                    "REFRIG_ESTIMATE_VALID",
                ],
                output="REFRIG_LEVEL_STATUS",
                w=190,
                h=70,
            ),
            FBDBlock(
                "B_WB",
                BlockKind.FORMULA,
                "WET BULB",
                360,
                590,
                inputs=["ROOM_TEMP", "HUMIDITY"],
                output="WET_BULB",
                w=160,
            ),

            # Current-versus-baseline comparisons.
            FBDBlock(
                "B_FAN_DIFF",
                BlockKind.SUB,
                "FAN WATT DIFFERENCE",
                360,
                820,
                inputs=["FAN_POWER", "BASELINE_FAN_POWER"],
                output="FAN_POWER_DIFF_W",
                w=185,
            ),
            FBDBlock(
                "B_FAN_PCT",
                BlockKind.FORMULA,
                "FAN WATT CHANGE %",
                620,
                820,
                inputs=["FAN_POWER", "BASELINE_FAN_POWER"],
                output="FAN_POWER_CHANGE_PCT",
                w=185,
            ),
            FBDBlock(
                "B_TOTAL_DIFF",
                BlockKind.SUB,
                "TOTAL WATT DIFFERENCE",
                360,
                940,
                inputs=["TOTAL_POWER_W", "BASELINE_TOTAL_POWER_W"],
                output="TOTAL_POWER_DIFF_W",
                w=190,
            ),
            FBDBlock(
                "B_TOTAL_PCT",
                BlockKind.FORMULA,
                "TOTAL WATT CHANGE %",
                620,
                940,
                inputs=["TOTAL_POWER_W", "BASELINE_TOTAL_POWER_W"],
                output="TOTAL_POWER_CHANGE_PCT",
                w=190,
            ),
            FBDBlock(
                "B_DT_DIFF",
                BlockKind.SUB,
                "DELTA-T DIFFERENCE",
                360,
                1060,
                inputs=["DELTA_T", "BASELINE_DELTA_T"],
                output="DELTA_T_DIFF_C",
                w=185,
            ),
            FBDBlock(
                "B_DT_PCT",
                BlockKind.FORMULA,
                "DELTA-T CHANGE %",
                620,
                1060,
                inputs=["DELTA_T", "BASELINE_DELTA_T"],
                output="DELTA_T_CHANGE_PCT",
                w=185,
            ),

            # Electricity tariff cost.
            FBDBlock(
                "B_TARIFF_COST",
                BlockKind.FORMULA,
                "TARIFF COST",
                620,
                1220,
                inputs=[
                    "KWH",
                    "MONTHLY_BASE_KWH",
                    "TARIFF_PROFILE",
                    "CUSTOM_TARIFF_RATE",
                ],
                output="COST",
                w=205,
                h=90,
            ),
        ]

        for block in blocks:
            self._add_block(p, block)

        out_positions = {
            "DELTA_T": (1120, 80),
            "TOTAL_POWER_W": (1120, 150),
            "KW": (1120, 220),
            "SAT_TEMP": (1120, 350),
            "SAT_TEMP_VALID": (1360, 350),
            "SUPERHEAT": (1120, 420),
            "SH_DEVIATION": (1120, 490),
            "REFRIG_LEVEL_EST_PCT": (1120, 560),
            "REFRIG_LEVEL_STATUS": (1120, 630),
            "REFRIG_ESTIMATE_VALID": (1360, 630),
            "WET_BULB": (1120, 700),
            "FAN_POWER_DIFF_W": (1120, 820),
            "FAN_POWER_CHANGE_PCT": (1120, 890),
            "TOTAL_POWER_DIFF_W": (1120, 960),
            "TOTAL_POWER_CHANGE_PCT": (1120, 1030),
            "DELTA_T_DIFF_C": (1120, 1100),
            "DELTA_T_CHANGE_PCT": (1120, 1170),
            "KWH": (1120, 1270),
            "COST": (1120, 1340),
        }

        for name, (x, y) in out_positions.items():
            self._add_block(
                p,
                FBDBlock(
                    f"OUT_{name}",
                    BlockKind.OUTPUT,
                    name,
                    x,
                    y,
                    w=220,
                    h=52,
                    inputs=[name],
                ),
            )

    def _build_alarm_page(self) -> None:
        p = "Alarms"

        bool_inputs = [
            "HVAC_RUNNING",
            "COMPRESSOR_RUNNING",
            "FAN_MAX",
            "DOOR_OPEN",
            "WINDOW_OPEN",
            "DRAIN_LEVEL_HIGH",
            "ALARM_RESET",
            "FILTER_RESET",
        ]

        y = 80
        for name in bool_inputs:
            self._add_block(
                p,
                FBDBlock(
                    f"IN_{name}",
                    BlockKind.INPUT,
                    name,
                    40,
                    y,
                    w=180,
                    h=48,
                    output=name,
                    editable=True,
                ),
            )
            y += 62

        self._add_block(
            p,
            FBDBlock(
                "IN_ALM_ACTUAL_FAN_SPEED", BlockKind.INPUT,
                "ACTUAL_FAN_SPEED", 40, 590, w=180, h=48,
                output="ACTUAL_FAN_SPEED", editable=False,
            ),
        )
        for block_id, alias, y_position in (
            (
                "B_REF_ALM_CAPTURE_SPEED_DT",
                "REF_ALM_CAPTURE_SPEED_DT",
                660,
            ),
            (
                "B_REF_ALM_CAPTURE_SPEED_FAN",
                "REF_ALM_CAPTURE_SPEED_FAN",
                730,
            ),
        ):
            source = self.signals["ACTUAL_FAN_SPEED"]
            if alias not in self.signals:
                self.signals[alias] = Signal(
                    name=alias,
                    data_type=source.data_type,
                    value=source.value,
                    unit=source.unit,
                    address=self._allocate_signal_address(),
                )
            self.FLAG_source_by_alias[alias] = "ACTUAL_FAN_SPEED"
            self._add_block(
                p,
                FBDBlock(
                    block_id, BlockKind.FLAG, "FLAG",
                    40, y_position, w=180, h=48,
                    output=alias, parameter="ACTUAL_FAN_SPEED",
                    protected=True,
                ),
            )

        # Low-refrigerant alarm.
        self._add_block(
            p,
            FBDBlock(
                "B_LOW_DT",
                BlockKind.LT,
                "LT_REAL",
                300,
                80,
                inputs=["DELTA_T"],
                output="LOW_DELTA_T",
                parameter=3.0,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_HIGH_SH",
                BlockKind.GT,
                "GT_REAL",
                300,
                170,
                inputs=["SUPERHEAT"],
                output="HIGH_SUPERHEAT",
                parameter=10.0,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_LOW_SP",
                BlockKind.LT,
                "LT_REAL",
                300,
                260,
                inputs=["SUCTION_PRESSURE"],
                output="LOW_SUCTION_PRESSURE",
                parameter=90.0,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_LR_AND",
                BlockKind.AND,
                "AND",
                500,
                140,
                inputs=[
                    "COMPRESSOR_RUNNING",
                    "LOW_DELTA_T",
                    "HIGH_SUPERHEAT",
                    "LOW_SUCTION_PRESSURE",
                ],
                output="LOW_REFRIG_COND",
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_LR_TON",
                BlockKind.TON,
                "TON 10 min",
                700,
                140,
                inputs=["LOW_REFRIG_COND"],
                output="_LR_TIMER",
                timer=TimerState(600.0),
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_LR_SR",
                BlockKind.SR,
                "SR",
                880,
                140,
                inputs=["_LR_TIMER", "ALARM_RESET"],
                output="LOW_REFRIG_ALARM",
                latch=LatchState(),
            ),
        )

        # Door/window alarm.
        self._add_block(
            p,
            FBDBlock(
                "B_DW_OR",
                BlockKind.OR,
                "OR",
                300,
                390,
                inputs=["DOOR_OPEN", "WINDOW_OPEN"],
                output="DOOR_WINDOW_OPEN",
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_DW_AND",
                BlockKind.AND,
                "AND",
                500,
                390,
                inputs=["HVAC_RUNNING", "DOOR_WINDOW_OPEN"],
                output="DOOR_ALARM_COND",
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_DW_TON",
                BlockKind.TON,
                "TON 10 min",
                700,
                390,
                inputs=["DOOR_ALARM_COND"],
                output="DOOR_WINDOW_ALARM",
                timer=TimerState(600.0),
                w=175,
            ),
        )

        # Drain/water alarm. It is non-latching and clears automatically
        # when DRAIN_LEVEL_HIGH returns to FALSE.
        self._add_block(
            p,
            FBDBlock(
                "B_DR_TON",
                BlockKind.TON,
                "TON 15 sec",
                520,
                540,
                inputs=["DRAIN_LEVEL_HIGH"],
                output="DRAIN_ALARM",
                timer=TimerState(15.0),
                w=175,
            ),
        )

        # Filter baseline capture and filter-condition inference.
        self._add_block(
            p,
            FBDBlock(
                "B_FILTER_CAPTURE_ALLOWED",
                BlockKind.FORMULA,
                "BASELINE CAPTURE PERMISSIVE",
                280,
                650,
                inputs=[
                    "FILTER_RESET", "HVAC_RUNNING", "COMPRESSOR_RUNNING",
                    "ACTUAL_FAN_SPEED", "FAN_POWER", "DELTA_T",
                ],
                output="FILTER_CAPTURE_ALLOWED",
                w=225,
                h=76,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_FILTER_CAPTURE_REJECTED",
                BlockKind.FORMULA,
                "CAPTURE REJECTED",
                540,
                650,
                inputs=["FILTER_RESET", "FILTER_CAPTURE_ALLOWED"],
                output="FILTER_CAPTURE_REJECTED",
                w=190,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_CAPTURE_DT_BASELINE",
                BlockKind.FORMULA,
                "CAPTURE ΔT BASELINE",
                280,
                730,
                inputs=[
                    "FILTER_CAPTURE_ALLOWED", "DELTA_T",
                    "REF_ALM_CAPTURE_SPEED_DT",
                ],
                output="BASELINE_DELTA_T",
                w=205,
                h=70,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_CAPTURE_FAN_BASELINE",
                BlockKind.FORMULA,
                "CAPTURE FAN WATT BASELINE",
                280,
                820,
                inputs=[
                    "FILTER_CAPTURE_ALLOWED", "FAN_POWER",
                    "REF_ALM_CAPTURE_SPEED_FAN",
                ],
                output="BASELINE_FAN_POWER",
                w=220,
                h=70,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_FILTER",
                BlockKind.FORMULA,
                "FILTER INFERENCE",
                560,
                760,
                inputs=[
                    "FAN_MAX",
                    "FAN_POWER_CHANGE_PCT",
                    "TOTAL_POWER_CHANGE_PCT",
                    "DELTA_T_CHANGE_PCT",
                    "LOW_REFRIG_ALARM",
                ],
                output="FILTER_ALARM_COND",
                w=205,
                h=90,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_F_TON",
                BlockKind.TON,
                "TON 30 min",
                810,
                760,
                inputs=["FILTER_ALARM_COND"],
                output="_F_TIMER",
                timer=TimerState(1800.0),
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_F_SR",
                BlockKind.SR,
                "FILTER ALARM SR",
                1010,
                760,
                inputs=["_F_TIMER", "FILTER_CAPTURE_ALLOWED"],
                output="CLEAN_FILTER_ALARM",
                latch=LatchState(),
                w=175,
            ),
        )

        # Sensor plausibility alarm. Invalid critical measurements must remain
        # distinguishable from a legitimate numeric zero.
        self._add_block(
            p,
            FBDBlock(
                "B_SENSOR_FAULT",
                BlockKind.FORMULA,
                "SENSOR PLAUSIBILITY",
                560,
                1010,
                inputs=[
                    "RETURN_AIR_TEMP", "SUPPLY_AIR_TEMP",
                    "SUCTION_PRESSURE", "DISCHARGE_PRESSURE",
                    "SUCTION_TEMP", "DISCHARGE_TEMP", "HUMIDITY",
                    "CURRENT", "VOLTAGE",
                ],
                output="SENSOR_FAULT_CONDITION",
                w=225,
                h=100,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_SENSOR_FAULT_TON",
                BlockKind.TON,
                "TON 5 sec",
                820,
                1020,
                inputs=["SENSOR_FAULT_CONDITION"],
                output="SENSOR_FAULT_ALARM",
                timer=TimerState(5.0),
                w=175,
            ),
        )

        # Master alarm.
        self._add_block(
            p,
            FBDBlock(
                "B_MASTER",
                BlockKind.OR,
                "MASTER OR",
                980,
                920,
                inputs=[
                    "LOW_REFRIG_ALARM",
                    "DOOR_WINDOW_ALARM",
                    "DRAIN_ALARM",
                    "CLEAN_FILTER_ALARM",
                    "SENSOR_FAULT_ALARM",
                ],
                output="MASTER_ALARM",
            ),
        )

        output_names = [
            "LOW_REFRIG_ALARM",
            "DOOR_WINDOW_ALARM",
            "DRAIN_ALARM",
            "CLEAN_FILTER_ALARM",
            "SENSOR_FAULT_ALARM",
            "MASTER_ALARM",
            "BASELINE_DELTA_T",
            "BASELINE_FAN_POWER",
            "FILTER_CAPTURE_ALLOWED",
            "FILTER_CAPTURE_REJECTED",
        ]

        for index, name in enumerate(output_names):
            self._add_block(
                p,
                FBDBlock(
                    f"OUT_{name}",
                    BlockKind.OUTPUT,
                    name,
                    1240,
                    100 + index * 82,
                    w=215,
                    h=52,
                    inputs=[name],
                ),
            )

    def _build_trip_page(self) -> None:
        p = "Trips"
        inputs = [
            "NO_FATAL", "DRAIN_LEVEL_HIGH", "SUCTION_PRESSURE",
            "LOW_PRESSURE_TRIP_LIMIT", "CURRENT", "MAX_CURRENT_LIMIT",
            "DISCHARGE_PRESSURE", "HIGH_PRESSURE_TRIP_LIMIT",
            "DISCHARGE_TEMP", "HIGH_DISCHARGE_TEMP_TRIP_LIMIT",
            "SUPPLY_AIR_TEMP", "ANTI_FREEZE_TRIP_LIMIT",
            "SAFETY_RESET",
        ]
        for index, name in enumerate(inputs):
            self._add_block(
                p,
                FBDBlock(
                    (
                        "IN_TRIP_ALARM_RESET"
                        if name == "SAFETY_RESET"
                        else f"IN_TRIP_{name}"
                    ), BlockKind.INPUT, name,
                    40, 80 + index * 72, output=name, editable=True,
                ),
            )

        blocks = [
            FBDBlock("B_FATAL_TRIP", BlockKind.NOT, "FATAL TRIP", 300, 80,
                     inputs=["NO_FATAL"], output="FATAL_TRIP"),
            FBDBlock("B_PRESSURE_MARGIN", BlockKind.SUB, "PRESSURE MARGIN", 300, 190,
                     inputs=["SUCTION_PRESSURE", "LOW_PRESSURE_TRIP_LIMIT"], output="_PRESSURE_TRIP_MARGIN"),
            FBDBlock("B_LOW_PRESSURE_TRIP", BlockKind.LT, "LOW PRESSURE TRIP", 510, 190,
                     inputs=["_PRESSURE_TRIP_MARGIN"], output="LOW_PRESSURE_TRIP", parameter=0.0, w=180),
            FBDBlock("B_CURRENT_MARGIN", BlockKind.SUB, "CURRENT MARGIN", 300, 310,
                     inputs=["CURRENT", "MAX_CURRENT_LIMIT"], output="_CURRENT_TRIP_MARGIN"),
            FBDBlock("B_OVERCURRENT_TRIP", BlockKind.GT, "OVERCURRENT TRIP", 510, 310,
                     inputs=["_CURRENT_TRIP_MARGIN"], output="OVERCURRENT_TRIP", parameter=0.0, w=180),
            FBDBlock("B_HIGH_PRESSURE_MARGIN", BlockKind.SUB, "HIGH PRESSURE MARGIN", 300, 450,
                     inputs=["DISCHARGE_PRESSURE", "HIGH_PRESSURE_TRIP_LIMIT"],
                     output="_HIGH_PRESSURE_MARGIN", w=190),
            FBDBlock("B_HIGH_PRESSURE_RAW", BlockKind.GT, "HIGH PRESSURE RAW", 520, 450,
                     inputs=["_HIGH_PRESSURE_MARGIN"], output="_HIGH_PRESSURE_RAW",
                     parameter=0.0, w=180),
            FBDBlock("B_HIGH_PRESSURE_ENABLE", BlockKind.AND, "COMPRESSOR VALID", 730, 450,
                     inputs=["COMPRESSOR_RUNNING", "_HIGH_PRESSURE_RAW"],
                     output="_HIGH_PRESSURE_COND", w=180),
            FBDBlock("B_HIGH_PRESSURE_TON", BlockKind.TON, "TON 3 sec", 940, 450,
                     inputs=["_HIGH_PRESSURE_COND"], output="HIGH_PRESSURE_TRIP",
                     timer=TimerState(3.0), w=175),
            FBDBlock("B_DISCH_TEMP_MARGIN", BlockKind.SUB, "DISCHARGE TEMP MARGIN", 300, 570,
                     inputs=["DISCHARGE_TEMP", "HIGH_DISCHARGE_TEMP_TRIP_LIMIT"],
                     output="_DISCH_TEMP_MARGIN", w=200),
            FBDBlock("B_HIGH_DISCH_TEMP_RAW", BlockKind.GT, "HIGH DISCH TEMP RAW", 520, 570,
                     inputs=["_DISCH_TEMP_MARGIN"], output="_HIGH_DISCH_TEMP_RAW",
                     parameter=0.0, w=190),
            FBDBlock("B_HIGH_DISCH_TEMP_ENABLE", BlockKind.AND, "COMPRESSOR VALID", 730, 570,
                     inputs=["COMPRESSOR_RUNNING", "_HIGH_DISCH_TEMP_RAW"],
                     output="_HIGH_DISCH_TEMP_COND", w=180),
            FBDBlock("B_HIGH_DISCH_TEMP_TON", BlockKind.TON, "TON 10 sec", 940, 570,
                     inputs=["_HIGH_DISCH_TEMP_COND"], output="HIGH_DISCHARGE_TEMP_TRIP",
                     timer=TimerState(10.0), w=175),
            FBDBlock("B_ANTI_FREEZE_MARGIN", BlockKind.SUB, "ANTI-FREEZE MARGIN", 300, 690,
                     inputs=["SUPPLY_AIR_TEMP", "ANTI_FREEZE_TRIP_LIMIT"],
                     output="_ANTI_FREEZE_MARGIN", w=190),
            FBDBlock("B_ANTI_FREEZE_RAW", BlockKind.LT, "ANTI-FREEZE RAW", 520, 690,
                     inputs=["_ANTI_FREEZE_MARGIN"], output="_ANTI_FREEZE_RAW",
                     parameter=0.0, w=180),
            FBDBlock("B_ANTI_FREEZE_ENABLE", BlockKind.AND, "COMPRESSOR VALID", 730, 690,
                     inputs=["COMPRESSOR_RUNNING", "_ANTI_FREEZE_RAW"],
                     output="_ANTI_FREEZE_COND", w=180),
            FBDBlock("B_ANTI_FREEZE_TON", BlockKind.TON, "TON 30 sec", 940, 690,
                     inputs=["_ANTI_FREEZE_COND"], output="ANTI_FREEZE_TRIP",
                     timer=TimerState(30.0), w=175),
            FBDBlock("B_SAFETY_TRIP_OR", BlockKind.OR, "ANY SAFETY TRIP", 740, 190,
                     inputs=[
                         "FATAL_TRIP", "DRAIN_LEVEL_HIGH", "LOW_PRESSURE_TRIP",
                         "OVERCURRENT_TRIP", "HIGH_PRESSURE_TRIP",
                         "HIGH_DISCHARGE_TEMP_TRIP", "ANTI_FREEZE_TRIP",
                         "SENSOR_FAULT_ALARM",
                     ],
                     output="SAFETY_TRIP_CONDITION", w=190, h=90),
            FBDBlock("B_SAFETY_TRIP_LATCH", BlockKind.SR, "SAFETY TRIP LATCH", 980, 190,
                     inputs=["SAFETY_TRIP_CONDITION", "SAFETY_RESET"], output="SAFETY_TRIP_LATCHED",
                     latch=LatchState(), w=190),
        ]
        for block in blocks:
            self._add_block(p, block)

        outputs = [
            "FATAL_TRIP", "DRAIN_LEVEL_HIGH", "LOW_PRESSURE_TRIP",
            "OVERCURRENT_TRIP", "HIGH_PRESSURE_TRIP",
            "HIGH_DISCHARGE_TEMP_TRIP", "ANTI_FREEZE_TRIP",
            "SENSOR_FAULT_ALARM", "SAFETY_TRIP_CONDITION",
            "SAFETY_TRIP_LATCHED",
        ]
        for index, name in enumerate(outputs):
            self._add_block(
                p,
                FBDBlock(f"OUT_TRIP_{name}", BlockKind.OUTPUT, name, 1250,
                         80 + index * 82, inputs=[name]),
            )

    def _build_permissive_page(self) -> None:
        p = "Permissive To Start"
        for index, name in enumerate(("SAFETY_TRIP_CONDITION", "SAFETY_TRIP_LATCHED")):
            self._add_block(
                p,
                FBDBlock(f"IN_PERM_{name}", BlockKind.INPUT, name, 40,
                         90 + index * 85, output=name, editable=False),
            )

        blocks = [
            FBDBlock("B_NOT_TRIP_LATCH", BlockKind.NOT, "NOT LATCHED", 360, 120,
                     inputs=["SAFETY_TRIP_LATCHED"], output="PERMISSIVE_TO_START", w=180),
            FBDBlock("B_NOT_TRIP_ACTIVE", BlockKind.NOT, "TRIP CONDITION CLEAR", 360, 250,
                     inputs=["SAFETY_TRIP_CONDITION"], output="_TRIP_CONDITION_CLEAR", w=190),
            FBDBlock("B_RESTART_REQUIRED", BlockKind.AND, "RESET REQUIRED", 650, 190,
                     inputs=["SAFETY_TRIP_LATCHED", "_TRIP_CONDITION_CLEAR"], output="RESTART_REQUIRED", w=180),
        ]
        for block in blocks:
            self._add_block(p, block)
        for index, name in enumerate(("PERMISSIVE_TO_START", "RESTART_REQUIRED")):
            self._add_block(
                p,
                FBDBlock(f"OUT_PERM_{name}", BlockKind.OUTPUT, name, 980,
                         120 + index * 110, inputs=[name]),
            )

    def _build_mode_page(self) -> None:
        p = "Modes"

        inputs = [
            "SMART_MODE",
            "LOGIC_BYPASS",
            "AC_RUN_COMMAND",
            "SAFETY_TRIP_CONDITION",
            "PERMISSIVE_TO_START",
            "PRESENCE",
            "LOCATION_AWAY",
            "LOCATION_IN_ZONE",
            "LOCATION_HOME",
            "NORMAL_SETPOINT",
            "NORMAL_FAN",
            "NORMAL_MODE",
        ]

        y = 80
        for name in inputs:
            self._add_block(
                p,
                FBDBlock(
                    f"IN_{name}",
                    BlockKind.INPUT,
                    name,
                    40,
                    y,
                    w=185,
                    h=48,
                    output=name,
                    editable=True,
                ),
            )

            y += 60

        # Smart-control enable and logic-bypass selection.
        self._add_block(
            p,
            FBDBlock(
                "B_NOT_BYPASS",
                BlockKind.NOT,
                "NOT",
                300,
                90,
                inputs=["LOGIC_BYPASS"],
                output="_NOT_BYPASS",
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_SMART_ACTIVE",
                BlockKind.AND,
                "SMART MODE ENABLE",
                500,
                90,
                inputs=["SMART_MODE", "_NOT_BYPASS"],
                output="SMART_CONTROL_ACTIVE",
                w=190,
            ),
        )

        # Water level trips the AC immediately. DRAIN_ALARM is delayed
        # for indication only and clears automatically when the level is low.
        self._add_block(
            p,
            FBDBlock(
                "B_WATER_TRIP",
                BlockKind.OR,
                "WATER TRIP",
                500,
                190,
                inputs=["DRAIN_LEVEL_HIGH", "DRAIN_ALARM"],
                output="WATER_TRIP",
                w=175,
            ),
        )

        # Empty-room timer.
        self._add_block(
            p,
            FBDBlock(
                "B_NOT_P",
                BlockKind.NOT,
                "NOT",
                300,
                320,
                inputs=["PRESENCE"],
                output="_NOT_PRESENCE",
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_EMPTY_AND",
                BlockKind.AND,
                "AND",
                500,
                320,
                inputs=["HVAC_RUNNING", "LOCATION_AWAY", "_NOT_PRESENCE"],
                output="_EMPTY_COND",
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_EMPTY_TON",
                BlockKind.TON,
                "TON 10 min",
                700,
                320,
                inputs=["_EMPTY_COND"],
                output="EMPTY_ROOM",
                timer=TimerState(600.0),
            ),
        )

        # Humidity status.
        self._add_block(
            p,
            FBDBlock(
                "B_HUM",
                BlockKind.GT,
                "GT_REAL",
                500,
                430,
                inputs=["HUMIDITY"],
                output="HIGH_HUMIDITY",
                parameter=65.0,
            ),
        )

        # One decision output only: ACTIVE_MODE.
        self._add_block(
            p,
            FBDBlock(
                "B_MODE_SELECT",
                BlockKind.SELECT,
                "MODE DECISION",
                760,
                160,
                inputs=[
                    "SAFETY_TRIP_CONDITION",
                    "PERMISSIVE_TO_START",
                    "SMART_CONTROL_ACTIVE",
                    "LOGIC_BYPASS",
                    "DOOR_WINDOW_OPEN",
                    "EMPTY_ROOM",
                    "HIGH_HUMIDITY",
                    "LOCATION_IN_ZONE",
                    "LOCATION_HOME",
                    "PRESENCE",
                    "WATER_TRIP",
                ],
                output="ACTIVE_MODE",
                w=210,
                h=120,
            ),
        )

        # Separate one-output blocks convert ACTIVE_MODE into final commands.
        command_blocks = [
            FBDBlock(
                "B_MODE_SP",
                BlockKind.FORMULA,
                "MODE TO SETPOINT",
                760,
                520,
                inputs=["ACTIVE_MODE", "NORMAL_SETPOINT"],
                output="FINAL_SP",
                w=200,
            ),
            FBDBlock(
                "B_MODE_FAN",
                BlockKind.FORMULA,
                "MODE TO FAN",
                760,
                610,
                inputs=["ACTIVE_MODE", "NORMAL_FAN"],
                output="FINAL_FAN",
                w=200,
            ),
            FBDBlock(
                "B_MODE_AC",
                BlockKind.FORMULA,
                "MODE TO AC MODE",
                760,
                700,
                inputs=["ACTIVE_MODE", "NORMAL_MODE"],
                output="FINAL_MODE",
                w=200,
            ),
            FBDBlock(
                "B_MODE_ENABLE",
                BlockKind.FORMULA,
                "MODE TO ENABLE",
                760,
                790,
                inputs=["ACTIVE_MODE", "AC_RUN_COMMAND"],
                output="HVAC_ENABLE_CMD",
                w=200,
            ),
        ]
        for block in command_blocks:
            self._add_block(p, block)

        outputs = [
            "SMART_CONTROL_ACTIVE",
            "WATER_TRIP",
            "ACTIVE_MODE",
            "HVAC_ENABLE_CMD",
            "FINAL_SP",
            "FINAL_FAN",
            "FINAL_MODE",
        ]

        for index, name in enumerate(outputs):
            self._add_block(
                p,
                FBDBlock(
                    f"OUT_{name}",
                    BlockKind.OUTPUT,
                    name,
                    1100,
                    100 + index * 92,
                    w=230,
                    h=58,
                    inputs=[name],
                ),
            )

    def _build_unit_status_page(self) -> None:
        """Expose fan-current calculation and LED priority as visible FBD logic."""
        p = "Unit Status"
        existing_ids = {
            block.block_id
            for block in self.blocks_by_page.get(p, [])
        }
        required_ids = {
            "B_ACTIVE_FILTER_BASELINE",
            "IN_STATUS_BASELINE_FAN_POWER_LOW",
            "IN_STATUS_BASELINE_FAN_POWER_MEDIUM",
            "IN_STATUS_BASELINE_FAN_POWER_HIGH",
            "IN_STATUS_ACTUAL_FAN_SPEED",
        }
        if required_ids.issubset(existing_ids):
            return
        # Unit Status is a protected built-in page. Rebuild only this page when
        # upgrading the original HIGH-only filter-life implementation.
        self.blocks_by_page[p] = []

        for index, name in enumerate(("FAN_POWER", "VOLTAGE", "POWER_FACTOR")):
            self._add_block(
                p,
                FBDBlock(
                    f"IN_STATUS_{name}", BlockKind.INPUT, name,
                    40, 90 + index * 90, output=name, editable=False,
                ),
            )
        self._add_block(
            p,
            FBDBlock(
                "B_FAN_CURRENT", BlockKind.FORMULA, "FAN CURRENT",
                360, 155,
                inputs=["FAN_POWER", "VOLTAGE", "POWER_FACTOR"],
                output="FAN_CURRENT", w=220, h=80,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "OUT_FAN_CURRENT", BlockKind.OUTPUT, "FAN_CURRENT",
                700, 165, inputs=["FAN_CURRENT"], w=220,
            ),
        )
        fan_power_alias = "REF_STATUS_FILTER_FAN_POWER"
        fan_power_source = self.signals["FAN_POWER"]
        if fan_power_alias not in self.signals:
            self.signals[fan_power_alias] = Signal(
                name=fan_power_alias,
                data_type=fan_power_source.data_type,
                value=fan_power_source.value,
                unit=fan_power_source.unit,
                address=self._allocate_signal_address(),
            )
        self.FLAG_source_by_alias[fan_power_alias] = "FAN_POWER"
        self._add_block(
            p,
            FBDBlock(
                "B_REF_STATUS_FILTER_FAN_POWER", BlockKind.FLAG, "FLAG",
                220, 280, output=fan_power_alias, parameter="FAN_POWER",
                protected=True,
            ),
        )
        for index, name in enumerate((
            "BASELINE_FAN_POWER_LOW",
            "BASELINE_FAN_POWER_MEDIUM",
            "BASELINE_FAN_POWER_HIGH",
        )):
            self._add_block(
                p,
                FBDBlock(
                    f"IN_STATUS_{name}", BlockKind.INPUT, name,
                    40, 360 + index * 80, output=name, editable=False,
                ),
            )
        self._add_block(
            p,
            FBDBlock(
                "IN_STATUS_ACTUAL_FAN_SPEED", BlockKind.INPUT,
                "ACTUAL_FAN_SPEED", 40, 600,
                output="ACTUAL_FAN_SPEED", editable=False,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_ACTIVE_FILTER_BASELINE", BlockKind.FORMULA,
                "SELECT SPEED BASELINE", 360, 430,
                inputs=[
                    "ACTUAL_FAN_SPEED",
                    "BASELINE_FAN_POWER_LOW",
                    "BASELINE_FAN_POWER_MEDIUM",
                    "BASELINE_FAN_POWER_HIGH",
                ],
                output="FILTER_LIFE_REFERENCE_W", w=250, h=100,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "B_FILTER_LIFE", BlockKind.FORMULA, "FILTER LIFE",
                700, 440,
                inputs=[fan_power_alias, "FILTER_LIFE_REFERENCE_W"],
                output="FILTER_LIFE_PCT", w=220, h=80,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "OUT_FILTER_LIFE_PCT", BlockKind.OUTPUT, "FILTER_LIFE_PCT",
                1020, 450, inputs=["FILTER_LIFE_PCT"], w=220,
            ),
        )

        for index, name in enumerate((
            "SAFETY_TRIP_LATCHED", "MASTER_ALARM", "HVAC_RUNNING",
        )):
            self._add_block(
                p,
                FBDBlock(
                    f"IN_STATUS_{name}", BlockKind.INPUT, name,
                    40, 730 + index * 90, output=name, editable=False,
                ),
            )
        self._add_block(
            p,
            FBDBlock(
                "B_AC_STATUS_LED", BlockKind.FORMULA, "LED PRIORITY",
                360, 795,
                inputs=["SAFETY_TRIP_LATCHED", "MASTER_ALARM", "HVAC_RUNNING"],
                output="AC_STATUS_LED", w=220, h=90,
            ),
        )
        self._add_block(
            p,
            FBDBlock(
                "OUT_AC_STATUS_LED", BlockKind.OUTPUT, "AC_STATUS_LED",
                700, 810, inputs=["AC_STATUS_LED"], w=220,
            ),
        )

    BLOCK_LIBRARY = {
        "INPUT TAG": BlockKind.INPUT,
        "OUTPUT TAG": BlockKind.OUTPUT,
        "FLAG": BlockKind.FLAG,
        "ADD_REAL": BlockKind.ADD,
        "SUB_REAL": BlockKind.SUB,
        "MUL_REAL": BlockKind.MUL,
        "DIV_REAL": BlockKind.DIV,
        "MOVE": BlockKind.MOVE,
        "GT_REAL": BlockKind.GT,
        "LT_REAL": BlockKind.LT,
        "AND": BlockKind.AND,
        "OR": BlockKind.OR,
        "NOT": BlockKind.NOT,
        "TON": BlockKind.TON,
        "SR": BlockKind.SR,
        "R410A PT LOOKUP": BlockKind.PT_LOOKUP,
    }

    @staticmethod
    def expected_input_count(kind: BlockKind) -> Optional[int]:
        fixed = {
            BlockKind.INPUT: 0,
            BlockKind.OUTPUT: 1,
            BlockKind.FLAG: 0,
            BlockKind.ADD: 2,
            BlockKind.SUB: 2,
            BlockKind.MUL: 2,
            BlockKind.MOVE: 1,
            BlockKind.GT: 1,
            BlockKind.LT: 1,
            BlockKind.NOT: 1,
            BlockKind.TON: 1,
            BlockKind.SR: 2,
            BlockKind.PT_LOOKUP: 1,
        }
        return fixed.get(kind)

    @staticmethod
    def default_title(kind: BlockKind) -> str:
        titles = {
            BlockKind.INPUT: "INPUT TAG",
            BlockKind.OUTPUT: "OUTPUT TAG",
            BlockKind.FLAG: "FLAG",
            BlockKind.ADD: "ADD_REAL",
            BlockKind.SUB: "SUB_REAL",
            BlockKind.MUL: "MUL_REAL",
            BlockKind.DIV: "DIV_REAL",
            BlockKind.MOVE: "MOVE",
            BlockKind.GT: "GT_REAL",
            BlockKind.LT: "LT_REAL",
            BlockKind.AND: "AND",
            BlockKind.OR: "OR",
            BlockKind.NOT: "NOT",
            BlockKind.TON: "TON",
            BlockKind.SR: "SR",
            BlockKind.PT_LOOKUP: "R410A PT LOOKUP",
        }
        return titles.get(kind, kind.value)

    def _new_user_block_id(self, kind: BlockKind) -> str:
        prefix = f"USER_{kind.value}_"
        used = {
            block.block_id
            for blocks in self.blocks_by_page.values()
            for block in blocks
        }
        number = 1
        while f"{prefix}{number:03d}" in used:
            number += 1
        return f"{prefix}{number:03d}"

    def _new_reference_alias(self, source_signal: str) -> str:
        clean = "".join(
            character if character.isalnum() else "_"
            for character in source_signal.upper()
        )
        number = 1
        while f"FLAG_{clean}_{number:03d}" in self.signals:
            number += 1
        return f"FLAG_{clean}_{number:03d}"

    def _infer_output_type(
        self,
        kind: BlockKind,
        input_signals: list[str],
    ) -> DataType:
        if kind in {
            BlockKind.AND,
            BlockKind.OR,
            BlockKind.NOT,
            BlockKind.GT,
            BlockKind.LT,
            BlockKind.TON,
            BlockKind.SR,
        }:
            return DataType.BOOL

        if kind in {BlockKind.FLAG, BlockKind.OUTPUT, BlockKind.MOVE} and input_signals:
            source = self.signals.get(input_signals[0])
            return source.data_type if source else DataType.REAL

        return DataType.REAL

    @staticmethod
    def _default_value_for_type(data_type: DataType) -> Any:
        if data_type == DataType.BOOL:
            return False
        if data_type == DataType.TEXT:
            return ""
        return 0.0

    def ensure_signal(
        self,
        name: str,
        data_type: DataType = DataType.REAL,
        default: Any = None,
        unit: str = "",
    ) -> Signal:
        clean_name = str(name).strip()
        if not clean_name:
            raise ValueError("Signal name cannot be empty")

        if clean_name not in self.signals:
            value = (
                self._default_value_for_type(data_type)
                if default is None
                else default
            )
            self.signals[clean_name] = Signal(
                name=clean_name,
                data_type=data_type,
                value=value,
                unit=unit,
                address=self._allocate_signal_address(),
            )
        return self.signals[clean_name]

    def _ensure_internal_logic_signals(self) -> None:
        """Declare every internal wire tag before the first scan."""
        definitions = (
            ("_VA", DataType.REAL, 0.0),
            ("_W", DataType.REAL, 0.0),
            ("_PRESSURE_TRIP_MARGIN", DataType.REAL, 0.0),
            ("_CURRENT_TRIP_MARGIN", DataType.REAL, 0.0),
            ("_HIGH_PRESSURE_MARGIN", DataType.REAL, 0.0),
            ("_HIGH_PRESSURE_RAW", DataType.BOOL, False),
            ("_HIGH_PRESSURE_COND", DataType.BOOL, False),
            ("_DISCH_TEMP_MARGIN", DataType.REAL, 0.0),
            ("_HIGH_DISCH_TEMP_RAW", DataType.BOOL, False),
            ("_HIGH_DISCH_TEMP_COND", DataType.BOOL, False),
            ("_ANTI_FREEZE_MARGIN", DataType.REAL, 0.0),
            ("_ANTI_FREEZE_RAW", DataType.BOOL, False),
            ("_ANTI_FREEZE_COND", DataType.BOOL, False),
            ("_LR_TIMER", DataType.BOOL, False),
            ("_F_TIMER", DataType.BOOL, False),
            ("_NOT_BYPASS", DataType.BOOL, False),
            ("_NOT_PRESENCE", DataType.BOOL, False),
            ("_EMPTY_COND", DataType.BOOL, False),
            ("_TRIP_CONDITION_CLEAR", DataType.BOOL, False),
        )
        for name, data_type, default in definitions:
            self.ensure_signal(name, data_type, default)

    def _ensure_split_ac_signals(self) -> None:
        """Upgrade older saved projects with the split-AC simulator tags."""
        definitions = (
            ("HVAC_RUNNING", DataType.BOOL, False, ""),
            ("COMPRESSOR_RUNNING", DataType.BOOL, False, ""),
            ("COOLING_DEMAND", DataType.BOOL, False, ""),
            ("COMPRESSOR_LOCKOUT", DataType.BOOL, False, ""),
            ("OUTDOOR_TEMP", DataType.REAL, 35.0, "°C"),
            ("DISCHARGE_TEMP", DataType.REAL, 37.0, "°C"),
            ("RETURN_AIR_TEMP", DataType.REAL, 26.0, "°C"),
            ("SUPPLY_AIR_TEMP", DataType.REAL, 16.0, "°C"),
            ("DISCHARGE_PRESSURE", DataType.REAL, 340.0, "psig"),
            ("HIGH_PRESSURE_TRIP_LIMIT", DataType.REAL, 500.0, "psig"),
            ("HIGH_DISCHARGE_TEMP_TRIP_LIMIT", DataType.REAL, 105.0, "°C"),
            ("ANTI_FREEZE_TRIP_LIMIT", DataType.REAL, 5.0, "°C"),
            ("THERMOSTAT_DIFFERENTIAL", DataType.REAL, 0.5, "°C"),
            ("COMPRESSOR_MIN_ON_S", DataType.REAL, 120.0, "s"),
            ("COMPRESSOR_MIN_OFF_S", DataType.REAL, 180.0, "s"),
            ("COMPRESSOR_RUNTIME_S", DataType.REAL, 0.0, "s"),
            ("COMPRESSOR_OFFTIME_S", DataType.REAL, 180.0, "s"),
            ("ACTUAL_FAN_SPEED", DataType.TEXT, "OFF", ""),
            ("FAN_CURRENT", DataType.REAL, 0.0, "A"),
            ("FILTER_LIFE_PCT", DataType.REAL, 100.0, "%"),
            ("BASELINE_FAN_POWER_LOW", DataType.REAL, 40.0, "W"),
            ("BASELINE_FAN_POWER_MEDIUM", DataType.REAL, 65.0, "W"),
            ("BASELINE_FAN_POWER_HIGH", DataType.REAL, 90.0, "W"),
            ("FILTER_LIFE_REFERENCE_W", DataType.REAL, 90.0, "W"),
            ("AC_STATUS_LED", DataType.TEXT, "OFF", ""),
            ("SAFETY_RESET", DataType.BOOL, False, ""),
            ("SIM_LOW_PRESSURE_FAULT", DataType.BOOL, False, ""),
            ("SIM_OVERCURRENT_FAULT", DataType.BOOL, False, ""),
            ("SIM_HIGH_PRESSURE_FAULT", DataType.BOOL, False, ""),
            ("SIM_HIGH_DISCHARGE_TEMP_FAULT", DataType.BOOL, False, ""),
            ("SIM_ANTI_FREEZE_FAULT", DataType.BOOL, False, ""),
            ("SIM_SENSOR_FAULT", DataType.BOOL, False, ""),
            ("SAT_TEMP_VALID", DataType.BOOL, True, ""),
            ("REFRIG_ESTIMATE_VALID", DataType.BOOL, False, ""),
            ("FILTER_CAPTURE_ALLOWED", DataType.BOOL, False, ""),
            ("FILTER_CAPTURE_REJECTED", DataType.BOOL, False, ""),
            ("FILTER_BASELINE_VALID", DataType.BOOL, True, ""),
            ("SENSOR_FAULT_CONDITION", DataType.BOOL, False, ""),
            ("SENSOR_FAULT_ALARM", DataType.BOOL, False, ""),
            ("HIGH_PRESSURE_TRIP", DataType.BOOL, False, ""),
            ("HIGH_DISCHARGE_TEMP_TRIP", DataType.BOOL, False, ""),
            ("ANTI_FREEZE_TRIP", DataType.BOOL, False, ""),
        )
        for name, data_type, default, unit in definitions:
            self.ensure_signal(name, data_type, default, unit)
        self._build_unit_status_page()

    def _assert_unique_producer(
        self, page: str, signal_name: str, exclude_block_id: Optional[str] = None,
    ) -> None:
        """Ensure graph evaluation and routing have exactly one local writer."""
        clean_name = str(signal_name).strip()
        if not clean_name:
            return
        conflict = next((
            block for block in self.blocks_by_page.get(page, [])
            if block.block_id != exclude_block_id
            and block.output == clean_name
            and block.kind != BlockKind.FLAG
        ), None)
        if conflict is not None:
            raise ValueError(
                f"Tag '{clean_name}' is already produced by {conflict.title} "
                f"({conflict.block_id}) on page '{page}'. Add a FLAG reference "
                "instead of a second producer."
            )

    def _validate_user_block_definition(
        self, kind: BlockKind, inputs: list[str], parameter: Any,
    ) -> None:
        def numeric_parameter(label: str) -> float:
            try:
                return float(parameter)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{label} requires a numeric parameter") from exc

        expected = self.expected_input_count(kind)
        if expected is not None and len(inputs) != expected:
            raise ValueError(f"{self.default_title(kind)} requires {expected} input(s)")
        if kind in (BlockKind.AND, BlockKind.OR) and len(inputs) < 2:
            raise ValueError(f"{kind.value} requires at least two inputs")
        if kind == BlockKind.DIV:
            if len(inputs) not in (1, 2):
                raise ValueError("DIV_REAL requires A/B, or A plus a constant divisor")
            if len(inputs) == 1 and numeric_parameter("DIV_REAL") == 0.0:
                raise ValueError("DIV_REAL constant divisor cannot be zero")
        if kind in (BlockKind.GT, BlockKind.LT):
            numeric_parameter(kind.value)
        if kind == BlockKind.TON and numeric_parameter("TON") < 0.0:
            raise ValueError("TON preset must be zero or greater")

        bool_kinds = {BlockKind.AND, BlockKind.OR, BlockKind.NOT, BlockKind.TON, BlockKind.SR}
        numeric_kinds = {
            BlockKind.ADD, BlockKind.SUB, BlockKind.MUL, BlockKind.DIV,
            BlockKind.GT, BlockKind.LT, BlockKind.PT_LOOKUP,
        }
        for signal_name in inputs:
            signal = self.signals.get(signal_name)
            if signal is None:
                raise ValueError(f"Input tag does not exist: {signal_name}")
            if kind in bool_kinds and signal.data_type != DataType.BOOL:
                raise ValueError(
                    f"{kind.value} requires BOOL inputs; {signal_name} is {signal.data_type.value}"
                )
            if kind in numeric_kinds and signal.data_type != DataType.REAL:
                raise ValueError(
                    f"{kind.value} requires REAL inputs; {signal_name} is {signal.data_type.value}"
                )

    def add_user_block(
        self,
        page: str,
        kind: BlockKind,
        x: int,
        y: int,
        input_signals: list[str],
        output_signal: Optional[str] = None,
        title: Optional[str] = None,
        parameter: Any = None,
        input_data_type: DataType = DataType.REAL,
        input_default: Any = None,
        input_unit: str = "",
    ) -> FBDBlock:
        if page not in self.blocks_by_page:
            self.blocks_by_page[page] = []

        inputs = [str(name).strip() for name in input_signals if str(name).strip()]
        if kind not in (BlockKind.INPUT, BlockKind.FLAG):
            self._validate_user_block_definition(kind, inputs, parameter)

        block_id = self._new_user_block_id(kind)
        block_title = title.strip() if title and title.strip() else self.default_title(kind)

        if kind == BlockKind.INPUT:
            if not output_signal:
                raise ValueError("INPUT TAG requires a tag name")
            self._assert_unique_producer(page, str(output_signal))
            tag = self.ensure_signal(
                output_signal,
                input_data_type,
                input_default,
                input_unit,
            )
            block = FBDBlock(
                block_id=block_id,
                kind=kind,
                title=block_title,
                x=int(x),
                y=int(y),
                w=170,
                h=54,
                output=tag.name,
                editable=True,
                user_created=True,
            )

        elif kind == BlockKind.FLAG:
            source_name = str(parameter or "").strip()
            if not source_name:
                raise ValueError("FLAG requires a source tag")
            source = self.signals.get(source_name)
            if source is None:
                raise ValueError(f"FLAG source tag does not exist: {source_name}")
            alias = self._new_reference_alias(source_name)
            self.signals[alias] = Signal(
                name=alias,
                data_type=source.data_type,
                value=source.value,
                unit=source.unit,
                address=self._allocate_signal_address(),
            )
            self.FLAG_source_by_alias[alias] = source_name
            block = FBDBlock(
                block_id=block_id,
                kind=kind,
                title="FLAG",
                x=int(x),
                y=int(y),
                w=120,
                h=55,
                output=alias,
                parameter=source_name,
                user_created=True,
            )

        else:
            output = str(output_signal or "").strip() or None
            if kind != BlockKind.OUTPUT and not output:
                raise ValueError(
                    f"{self.default_title(kind)} requires an output tag"
                )

            if output:
                self._assert_unique_producer(page, output)
                output_type = self._infer_output_type(kind, inputs)
                existing_output = self.signals.get(output)
                if existing_output is not None and existing_output.data_type != output_type:
                    raise ValueError(
                        f"Output tag {output} is {existing_output.data_type.value}; "
                        f"{self.default_title(kind)} produces {output_type.value}"
                    )
                self.ensure_signal(output, output_type)

            timer = None
            latch = None
            if kind == BlockKind.TON:
                timer = TimerState(preset_s=float(parameter or 1.0))
            elif kind == BlockKind.SR:
                latch = LatchState()

            block = FBDBlock(
                block_id=block_id,
                kind=kind,
                title=block_title,
                x=int(x),
                y=int(y),
                w=150,
                h=68,
                inputs=inputs,
                display_inputs=list(inputs),
                output=output,
                parameter=parameter,
                timer=timer,
                latch=latch,
                user_created=True,
            )

        self.blocks_by_page[page].append(block)
        self.rebuild_generated_references()
        return block

    def delete_block(self, page: str, block_id: str) -> bool:
        blocks = self.blocks_by_page.get(page, [])
        block = next(
            (candidate for candidate in blocks if candidate.block_id == block_id),
            None,
        )
        if block is None:
            return False
        if block.protected:
            raise ValueError("This block is protected and cannot be deleted")

        if block.output:
            dependent_blocks = [
                candidate
                for page_blocks in self.blocks_by_page.values()
                for candidate in page_blocks
                if candidate.block_id != block.block_id
                and any(
                    self.display_signal_name(input_name) == block.output
                    for input_name in candidate.inputs
                )
                and not (
                    candidate.kind == BlockKind.FLAG
                    and not candidate.user_created
                )
            ]
            if dependent_blocks:
                names = ", ".join(item.block_id for item in dependent_blocks[:4])
                raise ValueError(
                    f"Cannot delete {block.block_id}; its output {block.output} "
                    f"is still used by {names}. Reconnect or delete the consumers first."
                )

        blocks.remove(block)

        if block.kind == BlockKind.FLAG and block.output:
            if block.user_created:
                self.FLAG_source_by_alias.pop(block.output, None)
                self.signals.pop(block.output, None)

        self.rebuild_generated_references()
        return True

    def connect_blocks(
        self, page: str, source_block_id: str, destination_block_id: str,
        input_index: int,
    ) -> None:
        blocks = self.blocks_by_page.get(page, [])
        source = next((b for b in blocks if b.block_id == source_block_id), None)
        destination = next((b for b in blocks if b.block_id == destination_block_id), None)
        if source is None or destination is None:
            raise ValueError("Source or destination block was not found on this page")
        if source is destination:
            raise ValueError("A block cannot be connected to itself")
        if not source.output:
            raise ValueError("The source block has no output")
        if not 0 <= int(input_index) < len(destination.inputs):
            raise ValueError("Destination input index is invalid")
        if source.kind == BlockKind.INPUT:
            existing_uses = [
                (block, index)
                for block in blocks
                for index, signal_name in enumerate(block.inputs)
                if signal_name == source.output
                and not (
                    block is destination and index == int(input_index)
                )
            ]
            if existing_uses:
                raise ValueError(
                    f"INPUT TAG {source.title} already has one direct connection. "
                    "Create a FLAG from this tag for every additional connection."
                )
        old_name = destination.inputs[int(input_index)]
        old_occurrence = sum(
            1 for name in destination.inputs[: int(input_index) + 1]
            if name == old_name
        )
        proposed = list(destination.inputs)
        proposed[int(input_index)] = source.output
        if destination.kind not in {BlockKind.OUTPUT, BlockKind.FORMULA, BlockKind.SELECT}:
            self._validate_user_block_definition(destination.kind, proposed, destination.parameter)
        destination.inputs = proposed
        display = list(destination.display_inputs or destination.inputs)
        matches = [index for index,name in enumerate(display) if name == old_name]
        if matches:
            display[matches[min(old_occurrence - 1, len(matches) - 1)]] = source.output
        destination.display_inputs = display

    def disconnect_block_input(
        self, page: str, destination_block_id: str, input_index: int,
    ) -> str:
        block = next(
            (b for b in self.blocks_by_page.get(page, []) if b.block_id == destination_block_id),
            None,
        )
        if block is None or not 0 <= int(input_index) < len(block.inputs):
            raise ValueError("Destination input was not found")
        old_name = block.inputs[int(input_index)]
        old_occurrence = sum(
            1 for name in block.inputs[: int(input_index) + 1]
            if name == old_name
        )
        old_signal = self.signals.get(old_name)
        data_type = old_signal.data_type if old_signal is not None else DataType.REAL
        sentinel = f"{self.UNCONNECTED_PREFIX}{block.block_id}_{int(input_index) + 1}"
        self.ensure_signal(sentinel, data_type)
        block.inputs[int(input_index)] = sentinel
        display = list(block.display_inputs or block.inputs)
        matches = [index for index,name in enumerate(display) if name == old_name]
        if matches:
            display[matches[min(old_occurrence - 1, len(matches) - 1)]] = sentinel
        block.display_inputs = display
        return old_name

    def rename_signal(self, old_name: str, new_name: str) -> None:
        old = str(old_name).strip()
        new = str(new_name).strip()
        if not old or not new:
            raise ValueError("Signal names cannot be empty")
        if old == new:
            return
        if new in self.signals:
            raise ValueError(f"Signal already exists: {new}")
        if old not in self.signals:
            raise ValueError(f"Signal not found: {old}")

        signal = self.signals.pop(old)
        signal.name = new
        self.signals[new] = signal

        for blocks in self.blocks_by_page.values():
            for block in blocks:
                block.inputs = [
                    new if name == old else name
                    for name in block.inputs
                ]
                block.display_inputs = [
                    new if name == old else name
                    for name in block.display_inputs
                ]
                if block.output == old:
                    block.output = new
                if (
                    block.kind == BlockKind.FLAG
                    and str(block.parameter) == old
                ):
                    block.parameter = new

        updated_mapping: dict[str, str] = {}
        for alias, source in self.FLAG_source_by_alias.items():
            updated_alias = new if alias == old else alias
            updated_source = new if source == old else source
            updated_mapping[updated_alias] = updated_source
        self.FLAG_source_by_alias = updated_mapping

    def update_input_block(
        self,
        page: str,
        block_id: str,
        tag_name: str,
        data_type: DataType,
        default_value: Any,
        unit: str,
        title: Optional[str] = None,
    ) -> FBDBlock:
        block = next(
            block
            for block in self.blocks_by_page[page]
            if block.block_id == block_id
        )
        if block.kind != BlockKind.INPUT or not block.output:
            raise ValueError("Selected block is not an INPUT TAG")

        old_name = block.output
        new_name = str(tag_name).strip()
        if not new_name:
            raise ValueError("INPUT TAG requires a tag name")
        self._assert_unique_producer(page, new_name, block.block_id)
        if old_name != new_name:
            self.rename_signal(old_name, new_name)

        signal = self.signals[new_name]
        signal.data_type = data_type
        signal.value = default_value
        signal.unit = unit
        block.output = new_name
        if title and title.strip():
            block.title = title.strip()
        self.rebuild_generated_references()
        return block

    def update_FLAG_block(
        self,
        page: str,
        block_id: str,
        source_tag: str,
    ) -> FBDBlock:
        block = next(
            block
            for block in self.blocks_by_page[page]
            if block.block_id == block_id
        )
        if block.kind != BlockKind.FLAG or not block.user_created:
            raise ValueError("Only explicit user-created FLAG blocks can be edited")

        source_name = str(source_tag).strip()
        source = self.signals.get(source_name)
        if source is None:
            raise ValueError(f"FLAG source tag does not exist: {source_name}")
        if not block.output:
            raise ValueError("FLAG has no alias output")

        block.parameter = source_name
        alias_signal = self.signals[block.output]
        alias_signal.data_type = source.data_type
        alias_signal.value = source.value
        alias_signal.unit = source.unit
        self.FLAG_source_by_alias[block.output] = source_name
        self.rebuild_generated_references()
        return block

    def update_block_logic(
        self,
        page: str,
        block_id: str,
        inputs: list[str],
        output_signal: Optional[str],
        parameter: Any,
        title: Optional[str] = None,
    ) -> FBDBlock:
        block = next(
            block
            for block in self.blocks_by_page[page]
            if block.block_id == block_id
        )

        if block.kind in (BlockKind.INPUT, BlockKind.FLAG):
            raise ValueError(
                "Use the input/tag-reference editor for this block type"
            )

        clean_inputs = [
            str(signal_name).strip()
            for signal_name in inputs
            if str(signal_name).strip()
        ]
        self._validate_user_block_definition(block.kind, clean_inputs, parameter)

        old_output = block.output
        new_output = str(output_signal or "").strip() or None

        if block.kind != BlockKind.OUTPUT and not new_output:
            raise ValueError("An output tag is required")

        if new_output:
            self._assert_unique_producer(page, new_output, block.block_id)
            output_type = self._infer_output_type(block.kind, clean_inputs)
            existing_output = self.signals.get(new_output)
            if existing_output is not None and existing_output.data_type != output_type:
                raise ValueError(
                    f"Output tag {new_output} is {existing_output.data_type.value}; "
                    f"{self.default_title(block.kind)} produces {output_type.value}"
                )
            self.ensure_signal(new_output, output_type)

        if old_output and new_output and old_output != new_output:
            for page_blocks in self.blocks_by_page.values():
                for candidate in page_blocks:
                    candidate.inputs = [
                        new_output if name == old_output else name
                        for name in candidate.inputs
                    ]
                    candidate.display_inputs = [
                        new_output if name == old_output else name
                        for name in candidate.display_inputs
                    ]

        block.inputs = clean_inputs
        block.display_inputs = list(clean_inputs)
        block.output = new_output
        block.parameter = parameter
        if title and title.strip():
            block.title = title.strip()

        if block.kind == BlockKind.TON:
            block.timer = TimerState(preset_s=float(parameter or 1.0))
        if block.kind == BlockKind.SR and block.latch is None:
            block.latch = LatchState()

        self.rebuild_generated_references()
        return block

    def _resolve_reference_alias(self, signal_name: str) -> str:
        current = signal_name
        visited: set[str] = set()
        while (
            current in self.FLAG_source_by_alias
            and current not in visited
        ):
            visited.add(current)
            current = self.FLAG_source_by_alias[current]
        return current

    def rebuild_generated_references(self) -> None:
        """Remove generated references and rebuild them after logic edits."""
        generated_mapping = {
            block.output: str(block.parameter)
            for blocks in self.blocks_by_page.values()
            for block in blocks
            if (
                block.kind == BlockKind.FLAG
                and not block.user_created
                and block.output
            )
        }

        def resolve_generated(signal_name: str) -> str:
            current = signal_name
            visited: set[str] = set()
            while current in generated_mapping and current not in visited:
                visited.add(current)
                current = generated_mapping[current]
            return current

        for page, blocks in list(self.blocks_by_page.items()):
            kept: list[FBDBlock] = []
            for block in blocks:
                if (
                    block.kind == BlockKind.FLAG
                    and not block.user_created
                ):
                    continue

                canonical_inputs = [
                    resolve_generated(name)
                    for name in block.inputs
                ]
                canonical_display = [
                    resolve_generated(name)
                    for name in (block.display_inputs or block.inputs)
                ]

                block.inputs = canonical_inputs
                block.display_inputs = (
                    canonical_display
                    if sorted(canonical_display) == sorted(canonical_inputs)
                    else list(canonical_inputs)
                )
                kept.append(block)
            self.blocks_by_page[page] = kept

        for alias in generated_mapping:
            self.signals.pop(alias, None)

        # Preserve explicit user-created FLAGerences.
        self.FLAG_source_by_alias = {
            block.output: str(block.parameter)
            for blocks in self.blocks_by_page.values()
            for block in blocks
            if (
                block.kind == BlockKind.FLAG
                and block.user_created
                and block.output
            )
        }

        self._initialize_display_inputs()

    def export_definition(self) -> dict[str, Any]:
        """Serialize the editable logic, excluding generated FLAGerences."""
        generated_mapping = {
            block.output: str(block.parameter)
            for blocks in self.blocks_by_page.values()
            for block in blocks
            if (
                block.kind == BlockKind.FLAG
                and not block.user_created
                and block.output
            )
        }

        def resolve_generated(signal_name: str) -> str:
            current = signal_name
            visited: set[str] = set()
            while current in generated_mapping and current not in visited:
                visited.add(current)
                current = generated_mapping[current]
            return current

        signals = []
        generated_aliases = set(generated_mapping)

        for name, signal in self.signals.items():
            if name in generated_aliases:
                continue
            signals.append(
                {
                    "name": name,
                    "data_type": signal.data_type.name,
                    "value": signal.value,
                    "unit": signal.unit,
                    "address": int(signal.address),
                }
            )

        pages: dict[str, list[dict[str, Any]]] = {}
        for page, blocks in self.blocks_by_page.items():
            serialized: list[dict[str, Any]] = []
            for block in blocks:
                if (
                    block.kind == BlockKind.FLAG
                    and not block.user_created
                ):
                    continue

                serialized.append(
                    {
                        "block_id": block.block_id,
                        "kind": block.kind.name,
                        "title": block.title,
                        "x": block.x,
                        "y": block.y,
                        "w": block.w,
                        "h": block.h,
                        "inputs": [
                            resolve_generated(name)
                            for name in block.inputs
                        ],
                        "display_inputs": [
                            resolve_generated(name)
                            for name in (
                                block.display_inputs or block.inputs
                            )
                        ],
                        "output": block.output,
                        "parameter": block.parameter,
                        "editable": block.editable,
                        "user_created": block.user_created,
                        "protected": block.protected,
                        "timer_preset_s": (
                            block.timer.preset_s
                            if block.timer is not None
                            else None
                        ),
                        "timer_elapsed_s": (
                            block.timer.elapsed_s if block.timer is not None else None
                        ),
                        "timer_q": block.timer.q if block.timer is not None else None,
                        "latch_q": (
                            block.latch.q
                            if block.latch is not None
                            else None
                        ),
                    }
                )
            pages[page] = serialized

        return {
            "version": 3,
            "energy_kwh": self.energy_kwh,
            "split_ac_runtime": {
                "compressor_on_elapsed_s": self._compressor_on_elapsed_s,
                "compressor_off_elapsed_s": self._compressor_off_elapsed_s,
                "low_pressure_trip_elapsed_s": self._low_pressure_trip_elapsed_s,
                "overcurrent_trip_elapsed_s": self._overcurrent_trip_elapsed_s,
            },
            "signals": signals,
            "pages": pages,
        }

    def import_definition(self, payload: dict[str, Any]) -> None:
        """Restore a saved editable logic definition."""
        signals_payload = payload.get("signals")
        pages_payload = payload.get("pages")
        if not isinstance(signals_payload, list) or not isinstance(pages_payload, dict):
            raise ValueError("Invalid logic definition")

        definition_version = int(payload.get("version", 1) or 1)
        legacy_names = {
            "IN_AIR_TEMP": "RETURN_AIR_TEMP",
            "OUT_AIR_TEMP": "SUPPLY_AIR_TEMP",
        }
        builtin_flag_aliases = set(self.FLAG_source_by_alias)
        builtin_signal_templates = {
            name: deepcopy(signal)
            for name, signal in self.signals.items()
            if name not in builtin_flag_aliases
        }
        builtin_block_templates: dict[str, list[FBDBlock]] = {}
        for page, blocks in self.blocks_by_page.items():
            templates: list[FBDBlock] = []
            for block in blocks:
                if block.kind == BlockKind.FLAG or block.user_created:
                    continue
                template = deepcopy(block)
                template.inputs = [
                    self.display_signal_name(name) for name in block.inputs
                ]
                template.display_inputs = list(template.inputs)
                templates.append(template)
            builtin_block_templates[page] = templates

        self.signals = {}
        self._next_signal_address = 1
        used_addresses: set[int] = set()

        for saved in signals_payload:
            data_type = DataType[str(saved["data_type"])]
            requested_address = int(saved.get("address", 0) or 0)

            if requested_address <= 0 or requested_address in used_addresses:
                requested_address = self._allocate_signal_address()

            used_addresses.add(requested_address)
            self._next_signal_address = max(
                self._next_signal_address,
                requested_address + 1,
            )

            saved_name = legacy_names.get(str(saved["name"]), str(saved["name"]))
            self.signals[saved_name] = Signal(
                name=saved_name,
                data_type=data_type,
                value=saved.get(
                    "value",
                    self._default_value_for_type(data_type),
                ),
                unit=str(saved.get("unit", "")),
                address=requested_address,
            )

        self.blocks_by_page = {}
        self.wires_by_page = {}
        self.FLAG_source_by_alias = {}

        for page, saved_blocks in pages_payload.items():
            page_blocks: list[FBDBlock] = []
            for saved in saved_blocks:
                kind = BlockKind[str(saved["kind"])]
                timer_preset = saved.get("timer_preset_s")
                timer_elapsed = saved.get("timer_elapsed_s", 0.0)
                timer_q = saved.get("timer_q", False)
                latch_q = saved.get("latch_q")

                block = FBDBlock(
                    block_id=str(saved["block_id"]),
                    kind=kind,
                    title=str(saved.get("title", kind.value)),
                    x=int(saved.get("x", 100)),
                    y=int(saved.get("y", 100)),
                    w=max(70, int(saved.get("w", 130))),
                    h=max(40, int(saved.get("h", 62))),
                    inputs=list(saved.get("inputs", [])),
                    display_inputs=list(saved.get("display_inputs", [])),
                    output=saved.get("output"),
                    parameter=saved.get("parameter"),
                    editable=bool(saved.get("editable", False)),
                    user_created=bool(saved.get("user_created", False)),
                    protected=bool(saved.get("protected", False)),
                    timer=(
                        TimerState(
                            float(timer_preset),
                            elapsed_s=float(timer_elapsed or 0.0),
                            q=bool(timer_q),
                        )
                        if timer_preset is not None
                        else None
                    ),
                    latch=(
                        LatchState(bool(latch_q))
                        if latch_q is not None
                        else None
                    ),
                )
                block.inputs = [legacy_names.get(name, name) for name in block.inputs]
                block.display_inputs = [
                    legacy_names.get(name, name) for name in block.display_inputs
                ]
                if block.output in legacy_names:
                    block.output = legacy_names[str(block.output)]
                    block.title = str(block.output)
                page_blocks.append(block)
            self.blocks_by_page[str(page)] = page_blocks

        if definition_version < 3:
            # Upgrade the built-in program while preserving all old block
            # coordinates and any additional user-created non-FLAG blocks.
            # FLAGs are regenerated from the upgraded semantic connections.
            for name, template in builtin_signal_templates.items():
                if name in self.signals:
                    continue
                cloned = deepcopy(template)
                cloned.address = self._allocate_signal_address()
                self.signals[name] = cloned

            upgraded_pages: dict[str, list[FBDBlock]] = {}
            for page, templates in builtin_block_templates.items():
                old_blocks = self.blocks_by_page.get(page, [])
                old_by_id = {block.block_id: block for block in old_blocks}
                upgraded: list[FBDBlock] = []
                for template in templates:
                    replacement = deepcopy(template)
                    previous = old_by_id.get(template.block_id)
                    if previous is not None:
                        replacement.x = previous.x
                        replacement.y = previous.y
                        replacement.w = template.w
                        replacement.h = template.h
                        if (
                            sorted(previous.display_inputs)
                            == sorted(replacement.inputs)
                        ):
                            replacement.display_inputs = list(previous.display_inputs)
                        if replacement.timer is not None and previous.timer is not None:
                            replacement.timer.elapsed_s = previous.timer.elapsed_s
                            replacement.timer.q = previous.timer.q
                        if replacement.latch is not None and previous.latch is not None:
                            replacement.latch.q = previous.latch.q
                    upgraded.append(replacement)
                upgraded.extend(
                    block for block in old_blocks
                    if block.user_created and block.kind != BlockKind.FLAG
                )
                upgraded_pages[page] = upgraded
            for page, blocks in self.blocks_by_page.items():
                if page not in upgraded_pages:
                    upgraded_pages[page] = [
                        block for block in blocks if block.kind != BlockKind.FLAG
                    ]
            self.blocks_by_page = upgraded_pages

        # Logic migration for projects saved before the manual-start and
        # dedicated safety-reset changes. IDs/coordinates remain untouched.
        for block in self.blocks_by_page.get("Trips", []):
            if block.block_id == "IN_TRIP_ALARM_RESET" and block.output == "ALARM_RESET":
                block.output = "SAFETY_RESET"
                block.title = "SAFETY_RESET"
            if block.block_id == "B_SAFETY_TRIP_LATCH":
                block.inputs = [
                    "SAFETY_RESET" if name == "ALARM_RESET" else name
                    for name in block.inputs
                ]
                block.display_inputs = [
                    "SAFETY_RESET" if name == "ALARM_RESET" else name
                    for name in (block.display_inputs or block.inputs)
                ]
        for block in self.blocks_by_page.get("Modes", []):
            if (
                block.block_id == "B_MODE_SELECT"
                and "WATER_TRIP" not in block.inputs
                and "FLAG_MODE_WATER_TRIP_SELECT" not in block.inputs
            ):
                block.inputs.append("WATER_TRIP")
                block.display_inputs.append("WATER_TRIP")

        self.energy_kwh = float(payload.get("energy_kwh", 0.0))
        runtime = payload.get("split_ac_runtime", {})
        if isinstance(runtime, dict):
            self._compressor_on_elapsed_s = float(runtime.get("compressor_on_elapsed_s", 0.0))
            self._compressor_off_elapsed_s = float(runtime.get("compressor_off_elapsed_s", 180.0))
            self._low_pressure_trip_elapsed_s = float(runtime.get("low_pressure_trip_elapsed_s", 0.0))
            self._overcurrent_trip_elapsed_s = float(runtime.get("overcurrent_trip_elapsed_s", 0.0))
        self._ensure_split_ac_signals()
        self._ensure_internal_logic_signals()
        # Loading a project never constitutes an operator start command.
        self.ensure_signal("AC_RUN_COMMAND", DataType.BOOL, False).value = False
        self._install_complete_visual_references()
        self.rebuild_generated_references()

    @staticmethod
    def _safe_FLAG_alias(page: str, signal_name: str) -> str:
        page_code = {
            "Calculations": "CALC",
            "Alarms": "ALM",
            "Modes": "MODE",
        }.get(page, "PAGE")
        clean = "".join(
            char if char.isalnum() else "_"
            for char in signal_name.upper()
        )
        return f"REF_LOCAL_{page_code}_{clean}"

    def display_signal_name(self, signal_name: str) -> str:
        """Resolve nested local references to the canonical process tag."""
        current = signal_name
        visited: set[str] = set()

        while (
            current in self.FLAG_source_by_alias
            and current not in visited
        ):
            visited.add(current)
            current = self.FLAG_source_by_alias[current]

        return "UNCONNECTED" if current.startswith(self.UNCONNECTED_PREFIX) else current

    def _inject_local_FLAGs(self) -> None:
        """
        Replace every off-page or internally-generated floating connection
        with a local FLAG block.

        A FLAG reads an existing tag without creating or writing
        a second process tag.
        """
        for page, blocks in self.blocks_by_page.items():
            original_blocks = list(blocks)
            local_outputs = {
                block.output
                for block in original_blocks
                if block.output
            }

            unresolved: list[str] = []
            for block in original_blocks:
                if block.kind == BlockKind.INPUT:
                    continue
                for signal_name in block.inputs:
                    if (
                        signal_name not in local_outputs
                        and signal_name in self.signals
                        and signal_name not in unresolved
                    ):
                        unresolved.append(signal_name)

            if not unresolved:
                continue

            reference_blocks: list[FBDBlock] = []
            aliases: dict[str, str] = {}

            # A local reference column is used when many tags are required.
            for index, source_signal in enumerate(unresolved):
                alias = self._safe_FLAG_alias(page, source_signal)
                aliases[source_signal] = alias
                self.FLAG_source_by_alias[alias] = source_signal

                source = self.signals[source_signal]
                self.signals[alias] = Signal(
                    name=alias,
                    data_type=source.data_type,
                    value=source.value,
                    unit=source.unit,
                    address=self._allocate_signal_address(),
                )

                row = index
                x = 215
                y = 62 + row * 64

                reference_blocks.append(
                    FBDBlock(
                        block_id=f"B_{alias}",
                        kind=BlockKind.FLAG,
                        title="FLAG",
                        x=x,
                        y=y,
                        w=75,
                        h=50,
                        inputs=[],
                        output=alias,
                        parameter=source_signal,
                    )
                )

            # Replace every unresolved input with its local FLAGerence.
            for block in original_blocks:
                block.inputs = [
                    aliases.get(signal_name, signal_name)
                    for signal_name in block.inputs
                ]

            # FLAGerences must refresh before their local consumers.
            self.blocks_by_page[page] = reference_blocks + original_blocks

    def _initialize_display_inputs(self) -> None:
        """Initialize visual terminal order without changing calculation order."""
        for blocks in self.blocks_by_page.values():
            for block in blocks:
                if not block.display_inputs:
                    block.display_inputs = list(block.inputs)

    @staticmethod
    def _FLAG_alias(
        page: str,
        signal_name: str,
        number: int,
    ) -> str:
        page_code = {
            "Calculations": "CALC",
            "Alarms": "ALM",
            "Modes": "MODE",
        }.get(page, "PAGE")
        clean = "".join(
            character if character.isalnum() else "_"
            for character in signal_name.upper()
        )
        return f"REF_{page_code}_{clean}_{number:02d}"

    def _inject_fanout_FLAGs(self) -> None:
        """
        A visible block output is allowed to feed only one wire.

        When the same calculated tag is required by additional blocks, a local
        FLAG block is inserted. The upstream calculation is NOT
        repeated. Example:

            R410A PT LOOKUP -> SAT_TEMP output tag
            FLAG SAT_TEMP -> SUPERHEAT subtraction block
        """
        for page, blocks in self.blocks_by_page.items():
            counter = 0

            while True:
                producers = {
                    block.output: block
                    for block in blocks
                    if block.output
                }

                consumers: dict[str, list[tuple[FBDBlock, int]]] = {}
                for block in blocks:
                    for input_index, signal_name in enumerate(block.inputs):
                        consumers.setdefault(signal_name, []).append(
                            (block, input_index)
                        )

                fanout_signal: Optional[str] = None
                uses: list[tuple[FBDBlock, int]] = []

                for signal_name, signal_uses in consumers.items():
                    if (
                        signal_name in producers
                        and len(signal_uses) > 1
                    ):
                        fanout_signal = signal_name
                        uses = signal_uses
                        break

                if fanout_signal is None:
                    break

                producer = producers[fanout_signal]

                # Prefer the output/tag block as the single direct connection.
                direct_use = next(
                    (
                        use
                        for use in uses
                        if use[0].kind == BlockKind.OUTPUT
                    ),
                    uses[0],
                )

                for consumer, input_index in list(uses):
                    if (consumer, input_index) == direct_use:
                        continue

                    counter += 1
                    alias = self._FLAG_alias(
                        page,
                        fanout_signal,
                        counter,
                    )
                    source = self.signals[fanout_signal]
                    self.signals[alias] = Signal(
                        name=alias,
                        data_type=source.data_type,
                        value=source.value,
                        unit=source.unit,
                        address=self._allocate_signal_address(),
                    )
                    self.FLAG_source_by_alias[alias] = fanout_signal

                    reference_block = FBDBlock(
                        block_id=f"B_{alias}",
                        kind=BlockKind.FLAG,
                        title="FLAG",
                        x=max(240, consumer.x - 145),
                        y=max(55, consumer.y + 10 + counter * 8),
                        w=115,
                        h=55,
                        inputs=[],
                        output=alias,
                        parameter=fanout_signal,
                    )

                    consumer.inputs[input_index] = alias
                    consumer_index = blocks.index(consumer)
                    blocks.insert(consumer_index, reference_block)

                    # Recalculate after one insertion. This keeps the process
                    # simple and guarantees every reference output has one user.
                    break
                else:
                    break

    def visual_inputs(self, block: FBDBlock) -> list[str]:
        return (
            list(block.display_inputs)
            if block.display_inputs
            else list(block.inputs)
        )

    def _evaluate_FLAG_blocks(self, page: str) -> None:
        """Refresh all local FLAGerences on a page."""
        for block in self.blocks_by_page[page]:
            if block.kind == BlockKind.FLAG:
                self._evaluate_block(block, 0.0)

    def _handle_filter_reset(self) -> None:
        """
        Capture a clean-filter baseline on the rising edge of FILTER_RESET.

        The reset also clears the filter timer and latch. Comparison values are
        recalculated immediately so the old dirty-filter condition cannot set
        the latch again during the same scan.
        """
        reset_signal = bool(
            self.signals.get("FILTER_RESET")
            and self.signals["FILTER_RESET"].value
        )
        rising_edge = reset_signal and not self._filter_reset_previous
        try:
            fan_power = float(self.signals["FAN_POWER"].value)
            delta_t = float(self.signals["DELTA_T"].value)
            valid_measurements = isfinite(fan_power) and isfinite(delta_t)
        except (KeyError, TypeError, ValueError):
            fan_power = 0.0
            delta_t = 0.0
            valid_measurements = False
        actual_speed = str(
            self.signals["ACTUAL_FAN_SPEED"].value
        ).upper()
        nominal_power_by_speed = {
            "LOW": 40.0,
            "MEDIUM": 65.0,
            "HIGH": 90.0,
        }
        speed_nominal_power = nominal_power_by_speed.get(actual_speed, 0.0)
        capture_allowed = bool(
            rising_edge
            and self.signals["HVAC_RUNNING"].value
            and self.signals["COMPRESSOR_RUNNING"].value
            and speed_nominal_power > 0.0
            and valid_measurements
            and fan_power > 1.0
            and delta_t >= 3.0
        )
        self._filter_capture_pulse = capture_allowed
        self.signals["FILTER_CAPTURE_ALLOWED"].value = capture_allowed
        self.signals["FILTER_CAPTURE_REJECTED"].value = bool(
            rising_edge and not capture_allowed
        )

        if capture_allowed:
            # Capture and reset are one accepted maintenance transaction.  A
            # rejected request cannot silence the existing filter alarm.
            # ΔT varies with airflow, so keep its established high-speed
            # reference unless the current capture is also at high speed.
            if actual_speed == "HIGH":
                self.signals["BASELINE_DELTA_T"].value = delta_t

            # Normalize a capture made at any physical speed into a common
            # high-speed reference, then derive all three speed baselines.
            normalized_high_power = (
                fan_power * 90.0 / speed_nominal_power
            )
            self.signals["BASELINE_FAN_POWER"].value = normalized_high_power
            self.signals["BASELINE_FAN_POWER_HIGH"].value = normalized_high_power
            self.signals["BASELINE_FAN_POWER_MEDIUM"].value = (
                normalized_high_power * 65.0 / 90.0
            )
            self.signals["BASELINE_FAN_POWER_LOW"].value = (
                normalized_high_power * 40.0 / 90.0
            )
            self.signals["FILTER_BASELINE_VALID"].value = True

            self._evaluate_FLAG_blocks("Calculations")
            affected_ids = {
                "B_FAN_DIFF", "B_FAN_PCT", "B_DT_DIFF", "B_DT_PCT",
            }
            for block in self.blocks_by_page.get("Calculations", []):
                if block.block_id in affected_ids:
                    self._evaluate_block(block, 0.0)
            self._evaluate_FLAG_blocks("Calculations")

            self.signals["FILTER_ALARM_COND"].value = False
            self.signals["_F_TIMER"].value = False
            self.signals["CLEAN_FILTER_ALARM"].value = False

            for block in self.blocks_by_page.get("Alarms", []):
                if block.block_id == "B_F_TON" and block.timer is not None:
                    block.timer.elapsed_s = 0.0
                    block.timer.q = False
                elif block.block_id == "B_F_SR" and block.latch is not None:
                    block.latch.q = False

        self._filter_reset_previous = reset_signal

    def evaluation_order(self, page: str) -> list[FBDBlock]:
        """Return a stable dependency order; cycles retain their visual order."""
        blocks = list(self.blocks_by_page.get(page, []))
        producers = {b.output: b.block_id for b in blocks if b.output}
        by_id = {b.block_id: b for b in blocks}
        position = {b.block_id: index for index, b in enumerate(blocks)}
        dependencies: dict[str, set[str]] = {}
        for block in blocks:
            dependency_signals = list(block.inputs)
            # A FLAG has no drawn input terminal, but it still reads its
            # parameter tag. Include that hidden read in the dependency graph
            # so the FLAG and its consumer always receive this scan's value.
            if block.kind == BlockKind.FLAG and block.parameter:
                dependency_signals.append(str(block.parameter))
            dependencies[block.block_id] = {
                producers[name]
                for name in dependency_signals
                if name in producers and producers[name] != block.block_id
            }
        ordered: list[FBDBlock] = []
        ready = sorted(
            (block_id for block_id, deps in dependencies.items() if not deps),
            key=position.get,
        )
        while ready:
            block_id = ready.pop(0)
            ordered.append(by_id[block_id])
            dependencies.pop(block_id, None)
            for candidate, deps in dependencies.items():
                if block_id in deps:
                    deps.remove(block_id)
                    if not deps and candidate not in ready:
                        ready.append(candidate)
            ready.sort(key=position.get)

        if dependencies:
            cycle_ids = sorted(dependencies, key=position.get)
            warning = f"Dependency cycle on {page}: {', '.join(cycle_ids)}"
            if warning not in self.execution_warnings:
                self.execution_warnings.append(warning)
            ordered.extend(by_id[block_id] for block_id in cycle_ids)
        return ordered

    def execute_scan(self, dt_s: float) -> None:
        # A scan interval is elapsed time and must never be negative.  Clamp it
        # once here so timers, energy and the plant model all use the same
        # validated value.
        dt_s = max(0.0, float(dt_s))
        # Internal signals used by the original default program.
        self.ensure_signal("_VA", DataType.REAL, 0.0)
        self.ensure_signal("_W", DataType.REAL, 0.0)
        self.ensure_signal("_LR_TIMER", DataType.BOOL, False)
        self.ensure_signal("_F_TIMER", DataType.BOOL, False)
        self.ensure_signal("_NOT_PRESENCE", DataType.BOOL, False)
        self.ensure_signal("_EMPTY_COND", DataType.BOOL, False)

        # Update plant/sensor values first so calculations, alarms and energy
        # all use the same current-scan physical state.
        self._update_split_ac(dt_s)

        calculation_blocks = self.evaluation_order("Calculations")

        # First pass: all calculation blocks except the tariff block.
        for block in calculation_blocks:
            if block.kind == BlockKind.INPUT:
                continue
            if block.block_id == "B_TARIFF_COST":
                continue
            self._evaluate_block(block, dt_s)

        # Built-in energy accumulator remains available even if its display
        # blocks are deleted. It uses the current KW tag when present.
        kw_signal = self.signals.get("KW")
        if kw_signal is not None:
            try:
                kw = max(0.0, float(kw_signal.value))
            except (TypeError, ValueError):
                kw = 0.0
            self.energy_kwh += kw * dt_s / 3600.0
            self.ensure_signal("KWH", DataType.REAL, 0.0, "kWh").value = self.energy_kwh

        self._evaluate_FLAG_blocks("Calculations")

        tariff_block = next(
            (
                block
                for block in calculation_blocks
                if block.block_id == "B_TARIFF_COST"
            ),
            None,
        )
        if tariff_block is not None:
            self._evaluate_block(tariff_block, dt_s)

        self._evaluate_FLAG_blocks("Calculations")
        self._handle_filter_reset()

        ordered_control_pages = (
            "Alarms", "Trips", "Permissive To Start", "Modes",
        )
        for page in ordered_control_pages:
            for block in self.evaluation_order(page):
                if block.kind == BlockKind.INPUT:
                    continue
                self._evaluate_block(block, dt_s)
            self._evaluate_FLAG_blocks(page)
            if page == "Trips" and bool(
                self.signals.get("SAFETY_TRIP_LATCHED")
                and self.signals["SAFETY_TRIP_LATCHED"].value
            ):
                # A trip always consumes the previous start command. Clearing
                # the trip only restores permissive; the operator must START.
                self.signals["AC_RUN_COMMAND"].value = False
                self.signals["COMPRESSOR_RUNNING"].value = False
                self.signals["HVAC_RUNNING"].value = False
                self.signals["CURRENT"].value = 0.0

        # Any additional user-created pages are also executable.
        for page, blocks in self.blocks_by_page.items():
            if page in {"Calculations", *ordered_control_pages}:
                continue
            for block in self.evaluation_order(page):
                if block.kind == BlockKind.INPUT:
                    continue
                self._evaluate_block(block, dt_s)
            self._evaluate_FLAG_blocks(page)

    def _update_split_ac(self, dt_s: float) -> None:
        """Simulate a fixed-speed split AC with realistic thermostat cycling."""
        self._ensure_split_ac_signals()
        def real(name: str, default: float) -> float:
            try:
                value = float(self.signals[name].value)
                return value if isfinite(value) else default
            except (KeyError, TypeError, ValueError):
                return default

        enabled = bool(
            self.signals.get("HVAC_ENABLE_CMD")
            and self.signals["HVAC_ENABLE_CMD"].value
        )
        mode = str(self.signals["FINAL_MODE"].value).upper()
        room = real("ROOM_TEMP", 27.0)
        setpoint = real("FINAL_SP", real("NORMAL_SETPOINT", 22.0))
        differential = max(0.1, real("THERMOSTAT_DIFFERENTIAL", 0.5))
        min_on = max(0.0, real("COMPRESSOR_MIN_ON_S", 120.0))
        min_off = max(0.0, real("COMPRESSOR_MIN_OFF_S", 180.0))
        compressor = bool(self.signals["COMPRESSOR_RUNNING"].value)

        demand = (
            room > setpoint - differential
            if compressor
            else room >= setpoint + differential
        )
        cooling_allowed = enabled and mode in {"COOLING", "COOL", "DRY", "AUTO"}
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

        requested_fan = str(self.signals["FINAL_FAN"].value).upper()
        if requested_fan not in {"AUTO", "LOW", "MEDIUM", "HIGH", "OFF"}:
            requested_fan = "AUTO"
        fan_running = enabled and requested_fan != "OFF"
        if not fan_running:
            actual_fan = "OFF"
        elif requested_fan == "AUTO":
            error = room - setpoint
            actual_fan = "HIGH" if error >= 2.0 else "MEDIUM" if error >= 1.0 else "LOW"
        else:
            actual_fan = requested_fan
        self.signals["COMPRESSOR_RUNNING"].value = compressor
        self.signals["HVAC_RUNNING"].value = fan_running or compressor
        self.signals["COOLING_DEMAND"].value = demand and cooling_allowed
        self.signals["COMPRESSOR_LOCKOUT"].value = (
            cooling_allowed and demand and not compressor
            and self._compressor_off_elapsed_s < min_off
        )
        self.signals["COMPRESSOR_RUNTIME_S"].value = self._compressor_on_elapsed_s
        self.signals["COMPRESSOR_OFFTIME_S"].value = self._compressor_off_elapsed_s

        self.signals["ACTUAL_FAN_SPEED"].value = actual_fan
        fan_power = {"OFF": 0.0, "LOW": 40.0, "MEDIUM": 65.0, "HIGH": 90.0}[actual_fan]
        self.signals["FAN_MAX"].value = actual_fan == "HIGH"
        normal_current = 8.0 if compressor else (fan_power / 230.0 if fan_running else 0.0)
        self.signals["CURRENT"].value = (
            20.0 if bool(self.signals["SIM_OVERCURRENT_FAULT"].value) else normal_current
        )
        self.signals["FAN_POWER"].value = fan_power
        target_supply = room - (10.0 if compressor else 0.5 if fan_running else 0.0)
        if bool(self.signals["SIM_ANTI_FREEZE_FAULT"].value):
            target_supply = 2.0
        response = min(1.0, dt_s / 20.0) if dt_s > 0.0 else 0.0
        supply = real("SUPPLY_AIR_TEMP", target_supply)
        self.signals["SUPPLY_AIR_TEMP"].value = (
            supply + (target_supply - supply) * response
        )
        self.signals["SUCTION_PRESSURE"].value = (
            65.0
            if bool(self.signals["SIM_LOW_PRESSURE_FAULT"].value)
            else 120.7 if compressor else 155.0
        )
        self.signals["SUCTION_TEMP"].value = 12.0 if compressor else room

        outdoor = real("OUTDOOR_TEMP", 35.0)
        discharge = real("DISCHARGE_TEMP", outdoor + 2.0)
        discharge_target = (
            min(105.0, max(55.0, outdoor + 30.0))
            if compressor
            else outdoor + 2.0
        )
        if bool(self.signals["SIM_HIGH_DISCHARGE_TEMP_FAULT"].value):
            discharge_target = 125.0
        discharge_response = min(1.0, dt_s / 45.0) if dt_s > 0.0 else 0.0
        self.signals["DISCHARGE_TEMP"].value = (
            discharge + (discharge_target - discharge) * discharge_response
        )
        if bool(self.signals["SIM_HIGH_PRESSURE_FAULT"].value):
            self.signals["DISCHARGE_PRESSURE"].value = 560.0
        elif compressor:
            self.signals["DISCHARGE_PRESSURE"].value = min(
                480.0, max(250.0, 280.0 + (outdoor - 20.0) * 4.0)
            )
        else:
            self.signals["DISCHARGE_PRESSURE"].value = 155.0
        heat_gain_c_per_s = (outdoor - room) / 14400.0
        cooling_c_per_s = 0.0030 if compressor else 0.0
        room += (heat_gain_c_per_s - cooling_c_per_s) * dt_s
        self.signals["ROOM_TEMP"].value = min(50.0, max(5.0, room))
        self.signals["RETURN_AIR_TEMP"].value = self.signals["ROOM_TEMP"].value
        humidity = real("HUMIDITY", 55.0)
        humidity_target = 48.0 if compressor else 58.0
        humidity += (humidity_target - humidity) * min(1.0, dt_s / 3600.0)
        self.signals["HUMIDITY"].value = min(100.0, max(0.0, humidity))
        if bool(self.signals["SIM_SENSOR_FAULT"].value):
            self.signals["RETURN_AIR_TEMP"].value = 999.0

    def _evaluate_block(self, b: FBDBlock, dt_s: float) -> None:
        for input_name in b.inputs:
            self.ensure_signal(input_name)
        vals = [self.signals[name].value for name in b.inputs]

        if b.kind == BlockKind.INPUT:
            return

        if b.kind == BlockKind.OUTPUT:
            if not vals or not b.output:
                return
            out = vals[0]

        elif b.kind == BlockKind.AND:
            out = all(bool(v) for v in vals)

        elif b.kind == BlockKind.OR:
            out = any(bool(v) for v in vals)

        elif b.kind == BlockKind.NOT:
            out = not bool(vals[0])

        elif b.kind == BlockKind.GT:
            raw = float(vals[0]) > float(b.parameter)
            if b.block_id == "B_OVERCURRENT_TRIP":
                valid = raw and bool(self.signals["COMPRESSOR_RUNNING"].value)
                self._overcurrent_trip_elapsed_s = (
                    self._overcurrent_trip_elapsed_s + max(0.0, dt_s) if valid else 0.0
                )
                out = self._overcurrent_trip_elapsed_s >= 2.0
            else:
                out = raw

        elif b.kind == BlockKind.LT:
            raw = float(vals[0]) < float(b.parameter)
            if b.block_id == "B_LOW_PRESSURE_TRIP":
                valid = raw and bool(self.signals["COMPRESSOR_RUNNING"].value)
                self._low_pressure_trip_elapsed_s = (
                    self._low_pressure_trip_elapsed_s + max(0.0, dt_s) if valid else 0.0
                )
                out = self._low_pressure_trip_elapsed_s >= 5.0
            else:
                out = raw

        elif b.kind == BlockKind.ADD:
            out = float(vals[0]) + float(vals[1])

        elif b.kind == BlockKind.SUB:
            out = float(vals[0]) - float(vals[1])

        elif b.kind == BlockKind.MUL:
            out = float(vals[0]) * float(vals[1])

        elif b.kind == BlockKind.DIV:
            denominator = (
                float(vals[1])
                if len(vals) >= 2
                else float(b.parameter)
            )
            out = float(vals[0]) / denominator if denominator != 0 else 0.0

        elif b.kind == BlockKind.MOVE:
            out = vals[0]

        elif b.kind == BlockKind.PT_LOOKUP:
            try:
                out = saturation_temp_r410a_psig(float(vals[0]))
            except ValueError:
                out = 0.0

        elif b.kind == BlockKind.TON:
            assert b.timer is not None
            out = b.timer.update(bool(vals[0]), dt_s)

        elif b.kind == BlockKind.SR:
            assert b.latch is not None
            out = b.latch.update(bool(vals[0]), bool(vals[1]))

        elif b.kind == BlockKind.FORMULA:
            formula_name = str(b.parameter or b.block_id)
            formula_name = self.FORMULA_LIBRARY.get(formula_name, formula_name)
            if formula_name == "B_TARIFF_COST":
                cost, currency = tariff_increment_cost(
                    profile=str(vals[2]),
                    base_kwh=float(vals[1]),
                    ac_kwh=float(vals[0]),
                    custom_rate=float(vals[3]),
                )
                self.signals["COST"].unit = currency
                self.signals["CUSTOM_TARIFF_RATE"].unit = f"{currency}/kWh"
                out = cost

            elif formula_name == "B_REF_LEVEL":
                valid = bool(vals[2])
                out = (
                    estimate_level_percent(
                        superheat_deviation_c=float(vals[0]),
                        sensitivity_pct_per_c=float(vals[1]),
                    )
                    if valid
                    else 0.0
                )

            elif formula_name == "B_REF_STATUS":
                out = classify_level(
                    estimated_level_pct=float(vals[0]),
                    valid=bool(vals[1]),
                )

            elif formula_name == "B_WB":
                t = float(vals[0])
                rh = max(0.0, min(100.0, float(vals[1])))
                out = (
                    t * atan(0.151977 * sqrt(rh + 8.313659))
                    + atan(t + rh)
                    - atan(rh - 1.676331)
                    + 0.00391838 * rh**1.5 * atan(0.023101 * rh)
                    - 4.686035
                )
            elif formula_name in {
                "B_FAN_PCT",
                "B_TOTAL_PCT",
                "B_DT_PCT",
            }:
                current = float(vals[0])
                baseline = float(vals[1])
                out = (
                    (current - baseline) / abs(baseline) * 100.0
                    if abs(baseline) > 1e-9
                    else 0.0
                )

            elif formula_name == "B_PT_VALID":
                try:
                    pressure = float(vals[0])
                    saturation_temp_r410a_psig(pressure)
                    out = isfinite(pressure)
                except (TypeError, ValueError):
                    out = False

            elif formula_name == "B_FILTER_CAPTURE_ALLOWED":
                # Rising-edge and measurement checks are performed once in
                # _handle_filter_reset; this block exposes that accepted pulse.
                out = bool(self.signals["FILTER_CAPTURE_ALLOWED"].value)

            elif formula_name == "B_FILTER_CAPTURE_REJECTED":
                out = bool(self.signals["FILTER_CAPTURE_REJECTED"].value)

            elif formula_name == "B_SENSOR_FAULT":
                try:
                    measured = [float(value) for value in vals]
                    ranges = (
                        (-20.0, 60.0),   # return air temperature
                        (-30.0, 50.0),   # supply air temperature
                        (0.0, 600.0),    # suction pressure
                        (0.0, 700.0),    # discharge pressure
                        (-50.0, 100.0),  # suction temperature
                        (-50.0, 160.0),  # discharge temperature
                        (0.0, 100.0),    # relative humidity
                        (0.0, 100.0),    # current
                        (100.0, 300.0),  # voltage
                    )
                    out = any(
                        not isfinite(value) or value < low or value > high
                        for value, (low, high) in zip(measured, ranges)
                    )
                except (TypeError, ValueError):
                    out = True

            elif formula_name == "B_FAN_CURRENT":
                fan_power = max(0.0, float(vals[0]))
                voltage = max(0.0, float(vals[1]))
                power_factor = max(0.0, min(1.0, float(vals[2])))
                denominator = voltage * power_factor
                out = fan_power / denominator if denominator > 1e-9 else 0.0

            elif formula_name == "B_AC_STATUS_LED":
                trip_active = bool(vals[0])
                alarm_active = bool(vals[1])
                ac_running = bool(vals[2])
                out = (
                    "RED" if trip_active
                    else "YELLOW" if alarm_active
                    else "GREEN" if ac_running
                    else "OFF"
                )

            elif formula_name == "B_ACTIVE_FILTER_BASELINE":
                speed = str(vals[0]).upper()
                baseline_by_speed = {
                    "LOW": max(0.0, float(vals[1])),
                    "MEDIUM": max(0.0, float(vals[2])),
                    "HIGH": max(0.0, float(vals[3])),
                }
                out = baseline_by_speed.get(speed, 0.0)

            elif formula_name == "B_FILTER_LIFE":
                fan_power = max(0.0, float(vals[0]))
                baseline = max(0.0, float(vals[1]))
                if fan_power <= 1.0 or baseline <= 1.0:
                    out = float(self.signals["FILTER_LIFE_PCT"].value)
                else:
                    deviation_pct = abs(fan_power - baseline) / baseline * 100.0
                    out = max(0.0, min(100.0, 100.0 - deviation_pct))

            elif formula_name == "B_CAPTURE_DT_BASELINE":
                speed = str(vals[2]).upper() if len(vals) > 2 else "HIGH"
                out = (
                    float(vals[1])
                    if self._filter_capture_pulse and speed == "HIGH"
                    else float(self.signals["BASELINE_DELTA_T"].value)
                )

            elif formula_name == "B_CAPTURE_FAN_BASELINE":
                speed = str(vals[2]).upper() if len(vals) > 2 else "HIGH"
                nominal_power = {
                    "LOW": 40.0,
                    "MEDIUM": 65.0,
                    "HIGH": 90.0,
                }.get(speed, 0.0)
                if self._filter_capture_pulse and nominal_power > 0.0:
                    out = float(vals[1]) * 90.0 / nominal_power
                else:
                    out = float(self.signals["BASELINE_FAN_POWER"].value)

            elif formula_name == "B_FILTER":
                fan_max = bool(vals[0])
                fan_change = float(vals[1])
                total_change = float(vals[2])
                delta_t_change = float(vals[3])
                low_refrigerant = bool(vals[4])

                valid_values = all(
                    isfinite(value)
                    for value in (
                        fan_change,
                        total_change,
                        delta_t_change,
                    )
                )

                out = (
                    fan_max
                    and not low_refrigerant
                    and valid_values
                    and abs(delta_t_change) >= 15.0
                    and (
                        abs(fan_change) >= 10.0
                        or abs(total_change) >= 10.0
                    )
                )

            elif formula_name == "B_MODE_SP":
                mode = str(vals[0])
                normal_setpoint = float(vals[1])
                # OFF/IDLE is represented by HVAC_ENABLE_CMD and FINAL_MODE,
                # not by inventing a 0 C temperature command.  Keeping the
                # operator's selected setpoint also prevents the front end
                # from displaying 0 C during a trip.
                if mode == "MAINTAIN_MIN_COOLING":
                    out = min(30.0, normal_setpoint + 2.0)
                elif mode == "PRE_COOLING":
                    out = max(16.0, normal_setpoint - 2.0)
                else:
                    out = min(30.0, max(16.0, normal_setpoint))

            elif formula_name == "B_MODE_FAN":
                mode = str(vals[0])
                normal_fan = str(vals[1])
                if mode in {"SAFETY_OFF", "WATER_LEVEL_TRIP", "IDLE"}:
                    out = "OFF"
                elif mode in {"MAINTAIN_MIN_COOLING", "DRY_MODE"}:
                    out = "LOW"
                elif mode == "PRE_COOLING":
                    out = "HIGH"
                else:
                    out = normal_fan

            elif formula_name == "B_MODE_AC":
                mode = str(vals[0])
                normal_mode = str(vals[1])
                if mode in {"SAFETY_OFF", "WATER_LEVEL_TRIP", "IDLE"}:
                    out = "OFF"
                elif mode == "DRY_MODE":
                    out = "DRY"
                elif mode in {"MAINTAIN_MIN_COOLING", "PRE_COOLING"}:
                    out = "COOLING"
                else:
                    out = normal_mode

            elif formula_name == "B_MODE_ENABLE":
                mode = str(vals[0])
                run_command = bool(vals[1]) if len(vals) > 1 else True
                out = run_command and mode not in {
                    "SAFETY_OFF",
                    "WATER_LEVEL_TRIP",
                    "IDLE",
                }

            else:
                out = False

        elif b.kind == BlockKind.FLAG:
            source_name = str(b.parameter)
            if source_name not in self.signals:
                raise KeyError(
                    f"Tag-reference source signal not found: {source_name}"
                )

            source_signal = self.signals[source_name]
            out = source_signal.value

            # A reference mirrors the source tag, including dynamic units.
            if b.output in self.signals:
                self.signals[b.output].unit = source_signal.unit

        elif b.kind == BlockKind.SELECT:
            safety_trip_active = bool(vals[0])
            permissive_to_start = bool(vals[1])
            smart_active = bool(vals[2])
            logic_bypass = bool(vals[3])
            door_window_open = bool(vals[4])
            empty_room = bool(vals[5])
            high_humidity = bool(vals[6])
            in_zone = bool(vals[7])
            home = bool(vals[8])
            presence = bool(vals[9])
            water_trip = bool(vals[10]) if len(vals) > 10 else False

            if water_trip:
                out = "WATER_LEVEL_TRIP"
            elif safety_trip_active:
                out = "SAFETY_OFF"
            elif not permissive_to_start:
                # A cleared trip never causes an automatic restart. The unit
                # remains idle until the operator resets the trip latch.
                out = "IDLE"
            elif logic_bypass or not smart_active:
                out = "LOGIC_BYPASS"
            elif door_window_open or empty_room:
                out = "MAINTAIN_MIN_COOLING"
            elif high_humidity:
                out = "DRY_MODE"
            elif in_zone:
                out = "PRE_COOLING"
            elif home or presence:
                out = "NORMAL_OPERATION"
            else:
                out = "IDLE"

        else:
            return

        if not b.output:
            return

        if b.output not in self.signals:
            data_type = DataType.BOOL if isinstance(out, bool) else (
                DataType.TEXT if isinstance(out, str) else DataType.REAL
            )
            self.signals[b.output] = Signal(
                name=b.output,
                data_type=data_type,
                value=out,
                address=self._allocate_signal_address(),
            )
        else:
            self.signals[b.output].value = out
