"""Interactive HVAC front end backed by the live FBD logic model."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any, Optional

from function_blocks import DataType

try:
    from PIL import Image, ImageTk
except ImportError:  # Tk PNG fallback keeps the application usable without Pillow.
    Image = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]


class HVACFrontend(tk.Toplevel):
    """Room, indoor-unit, and outdoor-unit views for the running simulator."""

    SCENE_ASSETS = {
        "room": "room-sensors-v3.png",
        "indoor": "indoor-sensors-v4.png",
        "outdoor": "outdoor-sensors-v3.png",
    }
    FAN_CHOICES = ("AUTO", "LOW", "MEDIUM", "HIGH")
    MODE_CHOICES = ("COOLING", "DRY", "FAN", "AUTO")
    FAULT_TESTS = (
        ("Low pressure", "SIM_LOW_PRESSURE_FAULT"),
        ("High pressure", "SIM_HIGH_PRESSURE_FAULT"),
        ("Overcurrent", "SIM_OVERCURRENT_FAULT"),
        ("Drain level high", "DRAIN_LEVEL_HIGH"),
        ("High discharge temperature", "SIM_HIGH_DISCHARGE_TEMP_FAULT"),
        ("Anti-freeze", "SIM_ANTI_FREEZE_FAULT"),
        ("Sensor fault", "SIM_SENSOR_FAULT"),
    )
    # Physical sensors are deliberately separated from inferred/calculated
    # values such as DELTA_T, SUPERHEAT, and refrigerant level.  Every entry
    # below is rendered as a live callout on its actual equipment scene.
    SENSOR_LAYOUTS: dict[str, tuple[dict[str, Any], ...]] = {
        "room": (
            {
                "coordinates": (350, 330, 510, 410),
                "label": "DOOR CONTACT",
                "signal_name": "DOOR_OPEN",
                "color": "#7048c8",
                "target": (329, 382),
                "state_text": ("OPEN", "CLOSED"),
                "alarm_when_true": True,
                "transparent": True,
            },
            {
                "coordinates": (832, 352, 954, 412),
                "label": "ROOM TEMP",
                "signal_name": "ROOM_TEMP",
                "color": "#2368e8",
                "layout": "embedded",
            },
            {
                "coordinates": (832, 412, 954, 474),
                "label": "HUMIDITY",
                "signal_name": "HUMIDITY",
                "color": "#168aad",
                "digits": 0,
                "layout": "embedded",
            },
            {
                "coordinates": (850, 28, 1030, 95),
                "label": "OCCUPANCY",
                "signal_name": "PRESENCE",
                "color": "#2a9d55",
                "target": (876, 110),
                "state_text": ("DETECTED", "CLEAR"),
                "transparent": True,
            },
            {
                "coordinates": (1096, 265, 1305, 345),
                "label": "WINDOW CONTACT",
                "signal_name": "WINDOW_OPEN",
                "color": "#7048c8",
                "target": (1077, 382),
                "state_text": ("OPEN", "CLOSED"),
                "alarm_when_true": True,
                "transparent": True,
            },
        ),
        "indoor": (
            {
                "coordinates": (210, 85, 455, 125),
                "label": "RETURN AIR TEMP",
                "signal_name": "RETURN_AIR_TEMP",
                "color": "#2368e8",
                "target": (257, 220),
                "layout": "inline",
            },
            {
                "coordinates": (210, 125, 455, 165),
                "label": "HUMIDITY",
                "signal_name": "HUMIDITY",
                "color": "#168aad",
                "digits": 0,
                "layout": "inline",
            },
            {
                "coordinates": (670, 800, 930, 875),
                "label": "SUPPLY AIR TEMP",
                "signal_name": "SUPPLY_AIR_TEMP",
                "color": "#f06a22",
                "target": (785, 708),
            },
            {
                "coordinates": (1215, 85, 1500, 135),
                "label": "FAN CURRENT",
                "signal_name": "FAN_CURRENT",
                "color": "#1caa45",
                "target": (1413, 342),
                "digits": 2,
                "layout": "inline",
            },
            {
                "coordinates": (990, 800, 1250, 875),
                "label": "DRAIN FLOAT",
                "signal_name": "DRAIN_LEVEL_HIGH",
                "color": "#247ba0",
                "target": (1165, 720),
                "state_text": ("HIGH", "NORMAL"),
                "alarm_when_true": True,
                "arrow": True,
                "marker": False,
            },
        ),
        "outdoor": (
            {
                "coordinates": (850, 815, 1115, 880),
                "label": "SUCTION PRESSURE",
                "signal_name": "SUCTION_PRESSURE",
                "color": "#2368e8",
                "target": (1127, 585),
            },
            {
                "coordinates": (740, 25, 970, 90),
                "label": "DISCHARGE PRESSURE",
                "signal_name": "DISCHARGE_PRESSURE",
                "color": "#f06a22",
                "target": (946, 276),
            },
            {
                "coordinates": (1180, 815, 1455, 880),
                "label": "SUCTION TEMPERATURE",
                "signal_name": "SUCTION_TEMP",
                "color": "#2368e8",
                "target": (1185, 670),
            },
            {
                "coordinates": (985, 25, 1215, 90),
                "label": "DISCHARGE TEMP",
                "signal_name": "DISCHARGE_TEMP",
                "color": "#f06a22",
                "target": (1002, 205),
            },
            {
                "coordinates": (1390, 305, 1625, 370),
                "label": "CURRENT",
                "signal_name": "CURRENT",
                "color": "#1caa45",
                "target": (1185, 352),
                "layout": "inline",
            },
        ),
    }

    def __init__(self, owner: Any) -> None:
        super().__init__(owner)
        self.owner = owner
        self.model = owner.model
        self.title("Smart AC")
        self.geometry("1380x820")
        self.minsize(960, 620)
        self.iconphoto(True, owner._app_icon)
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.scene = "room"
        self._render_key: Optional[tuple[str, int, int]] = None
        self._background_photo: Any = None
        self._image_box = (0.0, 0.0, 1.0, 1.0)
        self._hover_action: Optional[str] = None
        self._source_images: dict[str, Any] = {}
        self._tk_source_images: dict[str, tk.PhotoImage] = {}
        self._scene_sizes: dict[str, tuple[int, int]] = {}
        self._phone_source: Any = None
        self._phone_tk_source: Optional[tk.PhotoImage] = None
        self._phone_photo: Any = None
        self._phone_render_size: Optional[tuple[int, int]] = None
        self._fault_window: Optional[tk.Toplevel] = None

        self._create_toolbar()
        self.canvas = tk.Canvas(
            self,
            background="#111820",
            highlightthickness=0,
            cursor="arrow",
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", lambda _event: self._invalidate())
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._on_motion)

        self._load_images()
        # The visual front end is a live operating screen, so opening it starts
        # the simulation engine but never starts the AC command by itself.
        if not owner.running:
            owner.start()
        self.model.execute_scan(0.01)
        self.after(20, self._refresh)

    def _create_toolbar(self) -> None:
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(fill=tk.X)
        ttk.Label(
            bar,
            text="HVAC SIMULATION",
            font=("Segoe UI", 11, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 14))
        for scene, label in (
            ("room", "ROOM"),
            ("indoor", "INDOOR UNIT"),
            ("outdoor", "OUTDOOR UNIT"),
        ):
            ttk.Button(
                bar,
                text=label,
                command=lambda selected=scene: self.show_scene(selected),
            ).pack(side=tk.LEFT, padx=3)
        ttk.Separator(bar, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=10,
        )
        ttk.Button(bar, text="RUN SIMULATION", command=self.owner.start).pack(
            side=tk.LEFT, padx=3,
        )
        ttk.Button(bar, text="PAUSE", command=self.owner.stop).pack(
            side=tk.LEFT, padx=3,
        )
        ttk.Button(
            bar,
            text="EVENT HISTORY",
            command=self.owner.show_alarm_history,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            bar,
            text="FAULT TESTS",
            command=self._show_fault_tests,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            bar,
            text="LOGIC EDITOR",
            command=self.owner.show_logic_editor,
        ).pack(side=tk.RIGHT, padx=3)
        ttk.Button(bar, text="CLOSE", command=self.close).pack(
            side=tk.RIGHT, padx=3,
        )
        self.toolbar_status = ttk.Label(bar, text="", anchor="e")
        # Live values are presented at their physical sensor/display locations;
        # keeping this label unpacked avoids a clipped duplicate in the toolbar.

    def _load_images(self) -> None:
        asset_dir = Path(self.owner.app_dir) / "assets" / "hvac"
        for scene in ("room", "indoor", "outdoor"):
            path = asset_dir / self.SCENE_ASSETS[scene]
            if not path.exists():
                raise FileNotFoundError(f"Missing HVAC front-end asset: {path}")
            if Image is not None:
                source = Image.open(path).convert("RGB")
                self._source_images[scene] = source
                self._scene_sizes[scene] = source.size
            else:
                source = tk.PhotoImage(file=str(path))
                self._tk_source_images[scene] = source
                self._scene_sizes[scene] = (source.width(), source.height())
        phone_path = asset_dir / "smartphone.png"
        if not phone_path.exists():
            raise FileNotFoundError(
                f"Missing mobile-app launcher asset: {phone_path}",
            )
        if Image is not None:
            self._phone_source = Image.open(phone_path).convert("RGBA")
        else:
            self._phone_tk_source = tk.PhotoImage(file=str(phone_path))

    def close(self) -> None:
        self.owner._hvac_frontend = None
        self.destroy()
        try:
            if self.owner.state() == "withdrawn":
                self.owner.show_logic_editor()
        except tk.TclError:
            pass

    def show_scene(self, scene: str) -> None:
        if scene not in {"room", "indoor", "outdoor"}:
            return
        self.scene = scene
        self._invalidate()

    def _invalidate(self) -> None:
        self._render_key = None
        self.after_idle(self._refresh)

    def _refresh(self) -> None:
        if not self.winfo_exists():
            return
        width = max(2, self.canvas.winfo_width())
        height = max(2, self.canvas.winfo_height())
        key = (self.scene, width, height)
        if key != self._render_key:
            self._draw_background(width, height)
            self._render_key = key
        self.canvas.delete("overlay")
        if self.scene == "room":
            self._draw_room()
        elif self.scene == "indoor":
            self._draw_indoor()
        else:
            self._draw_outdoor()
        self._update_toolbar_status()
        self.after(250, self._refresh)

    def _draw_background(self, canvas_width: int, canvas_height: int) -> None:
        self.canvas.delete("all")
        source_width, source_height = self._scene_sizes[self.scene]
        scale = min(
            canvas_width / source_width,
            canvas_height / source_height,
        )
        image_width = max(1, int(source_width * scale))
        image_height = max(1, int(source_height * scale))
        x0 = (canvas_width - image_width) / 2
        y0 = (canvas_height - image_height) / 2

        if Image is not None and ImageTk is not None:
            source = self._source_images[self.scene]
            resized = source.resize((image_width, image_height), Image.Resampling.LANCZOS)
            self._background_photo = ImageTk.PhotoImage(resized)
        else:
            source = self._tk_source_images[self.scene]
            divisor = max(
                1,
                round(max(source_width / image_width, source_height / image_height)),
            )
            self._background_photo = source.subsample(divisor, divisor)
            image_width = self._background_photo.width()
            image_height = self._background_photo.height()
            x0 = (canvas_width - image_width) / 2
            y0 = (canvas_height - image_height) / 2

        self._image_box = (x0, y0, image_width, image_height)
        self.canvas.create_image(
            x0,
            y0,
            image=self._background_photo,
            anchor="nw",
            tags=("background",),
        )

    def _point(self, x: float, y: float) -> tuple[float, float]:
        x0, y0, width, height = self._image_box
        source_width, source_height = self._scene_sizes[self.scene]
        return (
            x0 + x / source_width * width,
            y0 + y / source_height * height,
        )

    def _rect(self, x1: float, y1: float, x2: float, y2: float) -> tuple[float, ...]:
        return (*self._point(x1, y1), *self._point(x2, y2))

    @property
    def _scale(self) -> float:
        source_width, source_height = self._scene_sizes[self.scene]
        return min(
            self._image_box[2] / source_width,
            self._image_box[3] / source_height,
        )

    def _font(self, size: int, bold: bool = False) -> tuple[str, int, str]:
        return (
            "Segoe UI",
            max(8, int(size * self._scale)),
            "bold" if bold else "normal",
        )

    def _signal_text(self, name: str, digits: int = 1) -> str:
        signal = self.model.signals.get(name)
        if signal is None:
            return "--"
        if signal.data_type == DataType.BOOL:
            return "ON" if bool(signal.value) else "OFF"
        if signal.data_type == DataType.REAL:
            try:
                value = f"{float(signal.value):.{digits}f}"
            except (TypeError, ValueError):
                value = str(signal.value)
            return f"{value}{(' ' + signal.unit) if signal.unit else ''}"
        return str(signal.value)

    def _bool(self, name: str) -> bool:
        signal = self.model.signals.get(name)
        return bool(signal and signal.value)

    def _panel(
        self,
        coordinates: tuple[float, float, float, float],
        fill: str = "#101820",
        outline: str = "#52d273",
        width: int = 2,
    ) -> None:
        self.canvas.create_rectangle(
            *self._rect(*coordinates),
            fill=fill,
            outline=outline,
            width=max(1, int(width * self._scale)),
            tags=("overlay",),
        )

    def _text(
        self,
        x: float,
        y: float,
        text: str,
        size: int = 22,
        color: str = "white",
        bold: bool = False,
        anchor: str = "center",
        width: Optional[float] = None,
    ) -> None:
        self.canvas.create_text(
            *self._point(x, y),
            text=text,
            fill=color,
            font=self._font(size, bold),
            anchor=anchor,
            width=(max(1, int(width * self._scale)) if width is not None else 0),
            justify=tk.CENTER,
            tags=("overlay",),
        )

    def _status_color(self, active: bool) -> str:
        return "#38e06f" if active else "#e04a4a"

    def _active_alerts(self) -> list[str]:
        """Return specific active faults and alarms in operator priority order."""
        conditions = (
            ("LOW_PRESSURE_TRIP", "LOW PRESSURE TRIP"),
            ("HIGH_PRESSURE_TRIP", "HIGH PRESSURE TRIP"),
            ("OVERCURRENT_TRIP", "OVERCURRENT TRIP"),
            ("HIGH_DISCHARGE_TEMP_TRIP", "HIGH DISCHARGE TEMP TRIP"),
            ("ANTI_FREEZE_TRIP", "ANTI-FREEZE TRIP"),
            ("SENSOR_FAULT_ALARM", "SENSOR FAULT ALARM"),
            ("DRAIN_LEVEL_HIGH", "DRAIN LEVEL HIGH"),
            ("FATAL_TRIP", "FATAL SAFETY TRIP"),
            ("LOW_REFRIG_ALARM", "LOW REFRIGERANT ALARM"),
            ("CLEAN_FILTER_ALARM", "CLEAN FILTER ALARM"),
            ("DOOR_WINDOW_ALARM", "DOOR / WINDOW ALARM"),
            ("DRAIN_ALARM", "DRAIN ALARM"),
        )
        alerts = [label for signal, label in conditions if self._bool(signal)]
        if not alerts and self._bool("SAFETY_TRIP_LATCHED"):
            alerts.append("SAFETY TRIP LATCHED - RESET REQUIRED")
        return alerts

    def _primary_alert(self) -> Optional[str]:
        alerts = self._active_alerts()
        return alerts[0] if alerts else None

    @staticmethod
    def _compact_alert(alert: Optional[str]) -> str:
        if alert is None:
            return "SYSTEM HEALTHY"
        compact = {
            "LOW PRESSURE TRIP": "LOW PRESSURE\nTRIP",
            "HIGH PRESSURE TRIP": "HIGH PRESSURE\nTRIP",
            "OVERCURRENT TRIP": "OVERCURRENT\nTRIP",
            "HIGH DISCHARGE TEMP TRIP": "DISCHARGE TEMP\nTRIP",
            "ANTI-FREEZE TRIP": "ANTI-FREEZE\nTRIP",
            "SENSOR FAULT ALARM": "SENSOR FAULT\nALARM",
            "DRAIN LEVEL HIGH": "DRAIN LEVEL\nHIGH",
            "FATAL SAFETY TRIP": "FATAL\nTRIP",
            "LOW REFRIGERANT ALARM": "LOW REFRIG\nALARM",
            "CLEAN FILTER ALARM": "CLEAN FILTER\nALARM",
            "DOOR / WINDOW ALARM": "DOOR/WINDOW\nALARM",
            "DRAIN ALARM": "DRAIN\nALARM",
            "SAFETY TRIP LATCHED - RESET REQUIRED": "RESET\nREQUIRED",
        }
        return compact.get(alert, alert)

    def _draw_top_status(self) -> None:
        self._panel((18, 18, 840, 70), fill="#0b141d", outline="#4f6b7a")
        engine = "RUN" if self.owner.running else "PAUSED"
        ac = "ON" if self._bool("AC_RUN_COMMAND") else "OFF"
        compressor = "ON" if self._bool("COMPRESSOR_RUNNING") else "OFF"
        self._text(
            36,
            44,
            f"SIM {engine}   |   AC {ac}   |   COMPRESSOR {compressor}   |   {self.model.signals['ACTIVE_MODE'].value}",
            14,
            "#d7eef8",
            True,
            "w",
        )
        alert = self._primary_alert()
        if alert is not None:
            self._panel((18, 76, 840, 126), fill="#7d1119", outline="#ff9ba2")
            self._text(36, 101, f"ACTIVE FAULT / ALARM: {alert}", 14, "white", True, "w")

    def _draw_room(self) -> None:
        setpoint = self._signal_text("NORMAL_SETPOINT", 0)
        mode = str(self.model.signals["NORMAL_MODE"].value)
        fan = str(self.model.signals["NORMAL_FAN"].value)
        alert = self._primary_alert()
        healthy = alert is None

        self._draw_top_status()
        # Live values are drawn directly into the physical LCD apertures.
        self._panel((990, 152, 1142, 188), fill="#050505", outline="#252525")
        self._text(1000, 170, f"{float(self.model.signals['NORMAL_SETPOINT'].value):.0f}°", 19, "white", True, "w")
        self._text(
            1085,
            170,
            self._compact_alert(alert),
            7 if alert else 8,
            self._status_color(healthy),
            True,
            "center",
            110,
        )

        self._panel((530, 387, 675, 555), fill="#b7c1ad", outline="#29312b")
        self._text(545, 412, mode, 12, "#101510", True, "w")
        self._text(602, 469, setpoint, 39, "#0b0d0b", True)
        self._text(602, 530, f"FAN {fan}", 15, "#0b0d0b", True)

        self._draw_mobile_launcher()
        self._draw_scene_sensors("room")

    def _draw_mobile_launcher(self) -> None:
        width = max(1, int(72 * self._scale))
        height = max(1, int(113 * self._scale))
        size = (width, height)
        if size != self._phone_render_size:
            if self._phone_source is not None and ImageTk is not None:
                resized = self._phone_source.resize(
                    size, Image.Resampling.LANCZOS,
                )
                self._phone_photo = ImageTk.PhotoImage(resized)
            elif self._phone_tk_source is not None:
                divisor = max(
                    1,
                    round(self._phone_tk_source.height() / height),
                )
                self._phone_photo = self._phone_tk_source.subsample(divisor, divisor)
            self._phone_render_size = size
        if self._phone_photo is None:
            return
        self.canvas.create_image(
            *self._point(24, 775),
            image=self._phone_photo,
            anchor="nw",
            tags=("overlay", "mobile_launcher"),
        )
        self._text(60, 905, "MOBILE APP", 9, "#0c4762", True)

    def _draw_indoor(self) -> None:
        self._draw_back_button()
        # The restored physical screen stays free of baked digits in the image;
        # these values and the hardware-style LED are driven live by the FBD.
        setpoint = float(self.model.signals["NORMAL_SETPOINT"].value)
        led_state = str(self.model.signals["AC_STATUS_LED"].value).upper()
        screen_status = {
            "RED": "TRIP",
            "YELLOW": "ALARM",
            "GREEN": "RUN",
            "OFF": "IDLE",
        }.get(led_state, "IDLE")
        screen_color = {
            "RED": "#ff4a54",
            "YELLOW": "#ffd13b",
            "GREEN": "#2fe36f",
            "OFF": "#aeb9bf",
        }.get(led_state, "#aeb9bf")
        self._text(1342, 482, f"{setpoint:.0f}°", 34, "white", True, "w")
        self._text(1432, 482, "❄", 26, "white", True)
        self._text(1498, 482, screen_status, 10, screen_color, True)
        self._draw_status_led(1570, 451)
        self._draw_scene_sensors("indoor")

    def _draw_outdoor(self) -> None:
        self._draw_back_button()
        self._draw_scene_sensors("outdoor")

    def _draw_status_led(self, x: float, y: float) -> None:
        state = str(
            self.model.signals.get("AC_STATUS_LED").value
            if self.model.signals.get("AC_STATUS_LED") is not None
            else "OFF"
        ).upper()
        color = {
            "GREEN": "#27e36f",
            "YELLOW": "#ffd13b",
            "RED": "#ff3f4b",
            "OFF": "#56616a",
        }.get(state, "#56616a")
        center_x, center_y = self._point(x, y)
        outer_radius = max(5, int(10 * self._scale))
        inner_radius = max(3, int(6 * self._scale))
        self.canvas.create_oval(
            center_x - outer_radius,
            center_y - outer_radius,
            center_x + outer_radius,
            center_y + outer_radius,
            fill="#20272c",
            outline="#eef5f7",
            width=max(1, int(self._scale)),
            tags=("overlay",),
        )
        self.canvas.create_oval(
            center_x - inner_radius,
            center_y - inner_radius,
            center_x + inner_radius,
            center_y + inner_radius,
            fill=color,
            outline=color,
            tags=("overlay",),
        )

    def _draw_back_button(self) -> None:
        self._panel((28, 25, 205, 82), fill="#1e5f96", outline="#d7efff")
        self._text(116, 53, "← BACK", 20, "white", True)

    def _sensor_label(
        self,
        coordinates: tuple[float, float, float, float],
        label: str,
        signal_name: str,
        color: str,
        target: Optional[tuple[float, float]] = None,
        digits: int = 1,
        state_text: Optional[tuple[str, str]] = None,
        alarm_when_true: bool = False,
        layout: str = "stacked",
        arrow: bool = False,
        marker: bool = True,
        transparent: bool = False,
    ) -> None:
        x1, y1, x2, y2 = coordinates
        if target is not None:
            target_x, target_y = target
            center_x = (x1 + x2) / 2
            center_y = (y1 + y2) / 2
            if target_y > y2:
                start_x = min(x2, max(x1, target_x))
                start_y = y2
            elif target_y < y1:
                start_x = min(x2, max(x1, target_x))
                start_y = y1
            elif target_x < x1:
                start_x, start_y = x1, center_y
            else:
                start_x, start_y = x2, center_y
            if start_y in (y1, y2):
                mid_y = (start_y + target_y) / 2
                route = (
                    *self._point(start_x, start_y),
                    *self._point(start_x, mid_y),
                    *self._point(target_x, mid_y),
                    *self._point(target_x, target_y),
                )
            else:
                mid_x = (start_x + target_x) / 2
                route = (
                    *self._point(start_x, start_y),
                    *self._point(mid_x, start_y),
                    *self._point(mid_x, target_y),
                    *self._point(target_x, target_y),
                )
            self.canvas.create_line(
                *route,
                fill=color,
                width=max(1, int(2 * self._scale)),
                joinstyle=tk.ROUND,
                arrow=tk.LAST if arrow else tk.NONE,
                arrowshape=(
                    max(6, int(10 * self._scale)),
                    max(7, int(12 * self._scale)),
                    max(3, int(5 * self._scale)),
                ),
                tags=("overlay",),
            )
            if marker:
                marker_x, marker_y = self._point(target_x, target_y)
                radius = max(3, int(6 * self._scale))
                self.canvas.create_oval(
                    marker_x - radius,
                    marker_y - radius,
                    marker_x + radius,
                    marker_y + radius,
                    fill=color,
                    outline="white",
                    width=max(1, int(self._scale)),
                    tags=("overlay",),
                )

        signal = self.model.signals.get(signal_name)
        reading = self._signal_text(signal_name, digits)
        reading_color = color
        if signal is not None and signal.data_type == DataType.BOOL:
            active = bool(signal.value)
            if state_text is not None:
                reading = state_text[0] if active else state_text[1]
            if alarm_when_true:
                reading_color = "#d62828" if active else "#1b9e3e"
            else:
                reading_color = "#1b9e3e" if active else "#657780"

        if layout == "embedded":
            self._panel(coordinates, fill="#d7d9d6", outline="#8c8f8c", width=1)
            self._text(x1 + 8, y1 + 15, label, 8, "#303532", True, "w")
            self._text((x1 + x2) / 2, y1 + (y2 - y1) * 0.68, reading, 15, "#111111", True)
        elif layout == "inline":
            if not transparent:
                self._panel(
                    coordinates,
                    fill="#f5f7f8",
                    outline=color,
                    width=1,
                )
            self._text(x1 + 10, (y1 + y2) / 2, label, 10, "#18242c", True, "w")
            self._text(x2 - 10, (y1 + y2) / 2, reading, 12, reading_color, True, "e")
        else:
            if not transparent:
                self._panel(coordinates, fill="#f5f7f8", outline=color)
            self._text(x1 + 12, y1 + (y2 - y1) * 0.32, label, 11, "#18242c", True, "w")
            self._text(
                x1 + 12,
                y1 + (y2 - y1) * 0.72,
                reading,
                15,
                reading_color,
                True,
                "w",
            )

    def _draw_scene_sensors(self, scene: str) -> None:
        for sensor in self.SENSOR_LAYOUTS.get(scene, ()):
            self._sensor_label(**sensor)

    def _show_fault_tests(self) -> None:
        if self._fault_window is not None:
            try:
                if self._fault_window.winfo_exists():
                    self._fault_window.lift()
                    self._fault_window.focus_force()
                    return
            except tk.TclError:
                pass
            self._fault_window = None

        window = tk.Toplevel(self)
        self._fault_window = window
        window.title("HVAC Fault Injection")
        window.transient(self)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self._close_fault_tests)

        frame = ttk.Frame(window, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="FAULT INJECTION",
            font=("Segoe UI", 12, "bold"),
        ).grid(row=0, column=0, sticky="w", pady=(0, 10))
        ttk.Label(
            frame,
            text="Use these switches only to test trips, alarms, and event history.",
        ).grid(row=1, column=0, sticky="w", pady=(0, 12))

        for row, (label, signal_name) in enumerate(self.FAULT_TESTS, start=2):
            value = tk.BooleanVar(value=self._bool(signal_name))
            ttk.Checkbutton(
                frame,
                text=label,
                variable=value,
                command=lambda name=signal_name, state=value: self._set_bool(
                    name, state.get(),
                ),
            ).grid(row=row, column=0, sticky="w", pady=3)

        ttk.Button(
            frame,
            text="RESET ALARMS / TRIPS",
            command=self.owner.reset_alarms,
        ).grid(row=10, column=0, sticky="ew", pady=(14, 0))
        window.update_idletasks()
        window.geometry(
            f"+{self.winfo_rootx() + 120}+{self.winfo_rooty() + 100}",
        )

    def _close_fault_tests(self) -> None:
        window = self._fault_window
        self._fault_window = None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                pass

    def _set_bool(self, name: str, value: bool) -> None:
        signal = self.model.ensure_signal(name, DataType.BOOL, False)
        signal.value = bool(value)
        self._commit_command()

    def _draw_fault_button(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        label: str,
        signal_name: str,
    ) -> None:
        active = self._bool(signal_name)
        self._panel(
            (x1, y1, x2, y2),
            fill="#a51e28" if active else "#253746",
            outline="#ffb3b8" if active else "#9fc5db",
        )
        self._text((x1 + x2) / 2, (y1 + y2) / 2, f"{label}: {'ON' if active else 'OFF'}", 16, "white", True)

    def _update_toolbar_status(self) -> None:
        self.toolbar_status.configure(
            text=(
                f"{self._signal_text('ROOM_TEMP', 0)} / "
                f"{self._signal_text('NORMAL_SETPOINT', 0)} / "
                f"{self._signal_text('ACTUAL_FAN_SPEED')}"
            )
        )

    def _source_coordinates(self, event: tk.Event) -> Optional[tuple[float, float]]:
        x0, y0, width, height = self._image_box
        source_width, source_height = self._scene_sizes[self.scene]
        if not (x0 <= event.x <= x0 + width and y0 <= event.y <= y0 + height):
            return None
        return (
            (event.x - x0) / width * source_width,
            (event.y - y0) / height * source_height,
        )

    @staticmethod
    def _inside(point: tuple[float, float], rect: tuple[float, float, float, float]) -> bool:
        x, y = point
        x1, y1, x2, y2 = rect
        return x1 <= x <= x2 and y1 <= y <= y2

    def _action_at(self, point: tuple[float, float]) -> Optional[str]:
        if self.scene != "room" and self._inside(point, (28, 25, 205, 82)):
            return "back"
        if self.scene == "room":
            actions = (
                ("indoor", (600, 68, 1168, 255)),
                ("outdoor", (1380, 620, 1668, 870)),
                ("power", (570, 575, 630, 630)),
                ("fan", (525, 630, 590, 680)),
                ("plus", (610, 630, 680, 680)),
                ("mode", (525, 680, 590, 720)),
                ("minus", (610, 680, 680, 720)),
                ("smart", (525, 720, 590, 765)),
                ("reset", (610, 720, 680, 765)),
                ("mobile", (10, 755, 105, 925)),
                ("door", (135, 345, 365, 835)),
                ("window", (1050, 345, 1315, 675)),
            )
        else:
            actions = ()
        return next((name for name, rect in actions if self._inside(point, rect)), None)

    def _on_motion(self, event: tk.Event) -> None:
        point = self._source_coordinates(event)
        action = self._action_at(point) if point is not None else None
        if action != self._hover_action:
            self._hover_action = action
            self.canvas.configure(cursor="hand2" if action else "arrow")

    def _on_click(self, event: tk.Event) -> None:
        point = self._source_coordinates(event)
        if point is None:
            return
        action = self._action_at(point)
        if action is None:
            return
        if action in {"indoor", "outdoor"}:
            self.show_scene(action)
        elif action == "back":
            self.show_scene("room")
        elif action == "power":
            self._toggle_power()
        elif action == "plus":
            self._change_setpoint(1.0)
        elif action == "minus":
            self._change_setpoint(-1.0)
        elif action == "fan":
            self._cycle_signal("NORMAL_FAN", self.FAN_CHOICES)
        elif action == "mode":
            self._cycle_signal("NORMAL_MODE", self.MODE_CHOICES)
        elif action == "smart":
            self.owner.control_mode.set(
                "BYPASS" if self.owner.control_mode.get() == "SMART" else "SMART"
            )
            self.owner._apply_control_mode()
        elif action == "reset":
            self.owner.reset_alarms()
        elif action == "mobile":
            self.owner.show_mobile_app()
        elif action == "door":
            self._toggle_bool("DOOR_OPEN")
        elif action == "window":
            self._toggle_bool("WINDOW_OPEN")
        elif action == "fault_low_pressure":
            self._toggle_bool("SIM_LOW_PRESSURE_FAULT")
        elif action == "fault_overcurrent":
            self._toggle_bool("SIM_OVERCURRENT_FAULT")
        elif action == "fault_drain":
            self._toggle_bool("DRAIN_LEVEL_HIGH")
        elif action == "fault_high_pressure":
            self._toggle_bool("SIM_HIGH_PRESSURE_FAULT")
        elif action == "fault_discharge_temp":
            self._toggle_bool("SIM_HIGH_DISCHARGE_TEMP_FAULT")
        elif action == "fault_anti_freeze":
            self._toggle_bool("SIM_ANTI_FREEZE_FAULT")
        elif action == "fault_sensor":
            self._toggle_bool("SIM_SENSOR_FAULT")

    def _toggle_power(self) -> None:
        if self._bool("AC_RUN_COMMAND"):
            self.owner.stop_ac()
            return
        if not self.owner.running:
            self.owner.start()
        # Refresh permissive state before applying the operator command.
        self.model.execute_scan(0.01)
        self.owner.start_ac()

    def _change_setpoint(self, change: float) -> None:
        signal = self.model.signals["NORMAL_SETPOINT"]
        signal.value = min(30.0, max(16.0, float(signal.value) + change))
        self._commit_command()

    def _cycle_signal(self, name: str, choices: tuple[str, ...]) -> None:
        signal = self.model.signals[name]
        current = str(signal.value).upper()
        try:
            index = choices.index(current)
        except ValueError:
            index = -1
        signal.value = choices[(index + 1) % len(choices)]
        self._commit_command()

    def _toggle_bool(self, name: str) -> None:
        signal = self.model.ensure_signal(name, DataType.BOOL, False)
        signal.value = not bool(signal.value)
        self._commit_command()

    def _commit_command(self) -> None:
        self.owner.dirty = True
        self.model.execute_scan(0.01)
        self.owner._capture_monitoring()
        self.owner._refresh()
