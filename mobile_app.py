"""Phone-sized Smart AC controller backed by the live FBD model."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from validation import validate_signal_value


class SmartACMobileApp(tk.Toplevel):
    """A responsive mobile-style controller for the desktop simulation."""

    BG = "#07131f"
    CARD = "#102638"
    CARD_2 = "#153247"
    TEXT = "#eaf8ff"
    MUTED = "#91aab8"
    CYAN = "#31d7ff"
    GREEN = "#35df83"
    RED = "#ff5d67"
    AMBER = "#ffbd59"
    FAN_CHOICES = ("AUTO", "LOW", "MEDIUM", "HIGH")
    MODE_CHOICES = ("COOLING", "DRY", "FAN", "AUTO")
    CURRENCY_CHOICES = ("SAR", "BHD", "AED", "USD", "EUR")
    COUNTRY_CONFIG = {
        "Saudi Arabia": {
            "currency": "SAR",
            "profiles": ("Saudi Residential",),
        },
        "Bahrain": {
            "currency": "BHD",
            "profiles": (
                "Bahrain Bahraini Single Account",
                "Bahrain Non-Bahraini / Multiple Accounts",
                "Bahrain Commercial",
            ),
        },
    }
    LOCATION_CHOICES = ("HOME", "IN ZONE", "AWAY")
    SENSOR_SIGNALS = (
        "ROOM_TEMP", "HUMIDITY", "RETURN_AIR_TEMP", "SUPPLY_AIR_TEMP",
        "DELTA_T", "OUTDOOR_TEMP", "SUCTION_PRESSURE",
        "DISCHARGE_PRESSURE", "SUCTION_TEMP", "DISCHARGE_TEMP",
        "CURRENT", "FAN_CURRENT", "VOLTAGE", "POWER_FACTOR", "FAN_POWER",
        "FILTER_LIFE_PCT", "FILTER_LIFE_REFERENCE_W",
        "SUPERHEAT", "REFRIG_LEVEL_EST_PCT", "REFRIG_LEVEL_STATUS",
    )
    SAFETY_SETTINGS: tuple[tuple[str, str], ...] = ()

    def __init__(self, owner: Any) -> None:
        super().__init__(owner)
        self.owner = owner
        self.model = owner.model
        self.title("Smart AC")
        self.geometry("470x820")
        self.minsize(410, 650)
        self.configure(background=self.BG)
        self.iconphoto(True, owner._app_icon)
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.temperature_unit = tk.StringVar(value="°C")
        self.notifications_enabled = tk.BooleanVar(value=True)
        self.setpoint_var = tk.StringVar()
        self.fan_var = tk.StringVar(value=str(self.model.signals["NORMAL_FAN"].value))
        self.mode_var = tk.StringVar(value=str(self.model.signals["NORMAL_MODE"].value))
        self.smart_var = tk.BooleanVar(
            value=bool(self.model.signals["SMART_MODE"].value),
        )
        self.tariff_var = tk.StringVar(
            value=str(self.model.signals["TARIFF_PROFILE"].value),
        )
        self.country_var = tk.StringVar(
            value=self._country_for_profile(self.tariff_var.get()),
        )
        available_profiles = self._profiles_for_country(self.country_var.get())
        if self.tariff_var.get() not in available_profiles:
            self.tariff_var.set(available_profiles[0])
        self.currency_var = tk.StringVar(
            value=self._currency_for_country(self.country_var.get()),
        )
        self.base_kwh_var = tk.StringVar(
            value=f"{float(self.model.signals['MONTHLY_BASE_KWH'].value):g}",
        )
        self.location_var = tk.StringVar(value=self._current_location())

        self._configure_styles()
        self._build_header()
        self._build_tabs()
        self._build_footer()
        self._refresh()

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        style.configure("Mobile.TNotebook", background=self.BG, borderwidth=0)
        style.configure(
            "Mobile.TNotebook.Tab",
            padding=(10, 7),
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "Mobile.Treeview",
            background="#0c1d2a",
            fieldbackground="#0c1d2a",
            foreground=self.TEXT,
            rowheight=26,
            borderwidth=0,
        )
        style.configure(
            "Mobile.Treeview.Heading",
            background="#18384d",
            foreground="#102638",
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "Filter.Horizontal.TProgressbar",
            troughcolor="#0c1d2a",
            background=self.GREEN,
            bordercolor="#24485e",
            lightcolor=self.GREEN,
            darkcolor=self.GREEN,
        )

    def _build_header(self) -> None:
        header = tk.Frame(self, bg=self.BG, padx=16, pady=12)
        header.pack(fill=tk.X)
        tk.Label(
            header,
            text="SMART AC",
            bg=self.BG,
            fg=self.TEXT,
            font=("Segoe UI", 15, "bold"),
        ).pack(side=tk.LEFT)
        self.connection_label = tk.Label(
            header,
            text="●  LIVE",
            bg=self.BG,
            fg=self.GREEN,
            font=("Segoe UI", 9, "bold"),
        )
        self.connection_label.pack(side=tk.RIGHT)

    def _build_tabs(self) -> None:
        self.notebook = ttk.Notebook(self, style="Mobile.TNotebook")
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))
        self.home_tab = tk.Frame(self.notebook, bg=self.BG)
        self.sensors_tab = tk.Frame(self.notebook, bg=self.BG)
        self.energy_tab = tk.Frame(self.notebook, bg=self.BG)
        self.settings_tab = tk.Frame(self.notebook, bg=self.BG)
        self.events_tab = tk.Frame(self.notebook, bg=self.BG)
        self.notebook.add(self.home_tab, text="HOME")
        self.notebook.add(self.sensors_tab, text="SENSORS")
        self.notebook.add(self.energy_tab, text="ENERGY")
        self.notebook.add(self.settings_tab, text="SETTINGS")
        self.notebook.add(self.events_tab, text="EVENTS")
        self._build_home()
        self._build_sensors()
        self._build_energy()
        self._build_settings()
        self._build_events()

    def _card(self, parent: tk.Misc, **pack: Any) -> tk.Frame:
        card = tk.Frame(
            parent,
            bg=self.CARD,
            highlightbackground="#24485e",
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        card.pack(**pack)
        return card

    def _build_home(self) -> None:
        status = self._card(self.home_tab, fill=tk.X, padx=8, pady=(8, 5))
        self.home_mode_label = tk.Label(
            status, text="", bg=self.CARD, fg=self.CYAN,
            font=("Segoe UI", 11, "bold"),
        )
        self.home_mode_label.pack(anchor="w")
        self.home_room_label = tk.Label(
            status, text="--", bg=self.CARD, fg=self.TEXT,
            font=("Segoe UI", 42, "bold"),
        )
        self.home_room_label.pack(pady=(4, 0))
        self.home_detail_label = tk.Label(
            status, text="", bg=self.CARD, fg=self.MUTED,
            font=("Segoe UI", 10),
        )
        self.home_detail_label.pack(pady=(0, 5))

        setpoint = self._card(self.home_tab, fill=tk.X, padx=8, pady=5)
        tk.Label(
            setpoint, text="SETPOINT", bg=self.CARD, fg=self.MUTED,
            font=("Segoe UI", 9, "bold"),
        ).pack()
        controls = tk.Frame(setpoint, bg=self.CARD)
        controls.pack(pady=6)
        self._round_button(controls, "−", lambda: self._change_setpoint(-1.0)).pack(side=tk.LEFT, padx=16)
        self.setpoint_label = tk.Label(
            controls, text="--", bg=self.CARD, fg=self.CYAN,
            font=("Segoe UI", 30, "bold"), width=7,
        )
        self.setpoint_label.pack(side=tk.LEFT)
        self._round_button(controls, "+", lambda: self._change_setpoint(1.0)).pack(side=tk.LEFT, padx=16)

        quick = self._card(self.home_tab, fill=tk.X, padx=8, pady=5)
        self.power_button = tk.Button(
            quick,
            text="POWER",
            command=self._toggle_power,
            bg="#17435a",
            fg="white",
            activebackground="#22617f",
            activeforeground="white",
            relief=tk.FLAT,
            font=("Segoe UI", 11, "bold"),
            padx=18,
            pady=10,
        )
        self.power_button.pack(side=tk.LEFT, padx=(0, 10))
        self.reset_button = tk.Button(
            quick,
            text="RESET TRIPS",
            command=self.owner.reset_alarms,
            bg="#4a2e33",
            fg="white",
            activebackground="#6b3c44",
            activeforeground="white",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=10,
        )
        self.reset_button.pack(side=tk.RIGHT)

        commands = self._card(self.home_tab, fill=tk.X, padx=8, pady=5)
        tk.Label(commands, text="MODE", bg=self.CARD, fg=self.MUTED).grid(row=0, column=0, sticky="w")
        tk.Label(commands, text="FAN", bg=self.CARD, fg=self.MUTED).grid(row=0, column=1, sticky="w", padx=(10, 0))
        mode = ttk.Combobox(commands, textvariable=self.mode_var, values=self.MODE_CHOICES, state="readonly", width=13)
        fan = ttk.Combobox(commands, textvariable=self.fan_var, values=self.FAN_CHOICES, state="readonly", width=13)
        mode.grid(row=1, column=0, sticky="ew", pady=5)
        fan.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=5)
        commands.columnconfigure(0, weight=1)
        commands.columnconfigure(1, weight=1)
        mode.bind("<<ComboboxSelected>>", lambda _event: self._apply_quick_commands())
        fan.bind("<<ComboboxSelected>>", lambda _event: self._apply_quick_commands())
        tk.Checkbutton(
            commands,
            text="Smart control",
            variable=self.smart_var,
            command=self._apply_quick_commands,
            bg=self.CARD,
            fg=self.TEXT,
            selectcolor=self.CARD_2,
            activebackground=self.CARD,
            activeforeground=self.TEXT,
            font=("Segoe UI", 10, "bold"),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        filter_card = self._card(self.home_tab, fill=tk.X, padx=8, pady=5)
        filter_header = tk.Frame(filter_card, bg=self.CARD)
        filter_header.pack(fill=tk.X)
        tk.Label(
            filter_header, text="FILTER LIFE", bg=self.CARD, fg=self.MUTED,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)
        self.filter_life_label = tk.Label(
            filter_header, text="--", bg=self.CARD, fg=self.GREEN,
            font=("Segoe UI", 11, "bold"),
        )
        self.filter_life_label.pack(side=tk.RIGHT)
        self.filter_life_progress = ttk.Progressbar(
            filter_card,
            orient=tk.HORIZONTAL,
            mode="determinate",
            maximum=100.0,
            style="Filter.Horizontal.TProgressbar",
        )
        self.filter_life_progress.pack(fill=tk.X, pady=(8, 2))
        self.filter_life_detail = tk.Label(
            filter_card, text="", bg=self.CARD, fg=self.MUTED,
            font=("Segoe UI", 8), anchor="w",
        )
        self.filter_life_detail.pack(fill=tk.X)

        self.active_alarm_label = tk.Label(
            self.home_tab,
            text="",
            bg=self.BG,
            fg=self.GREEN,
            justify=tk.LEFT,
            anchor="w",
            wraplength=420,
            font=("Segoe UI", 9, "bold"),
        )
        self.active_alarm_label.pack(fill=tk.X, padx=12, pady=8)

    def _round_button(self, parent: tk.Misc, text: str, command: Any) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg="#17435a",
            fg="white",
            activebackground="#22617f",
            activeforeground="white",
            relief=tk.FLAT,
            font=("Segoe UI", 18, "bold"),
            width=3,
        )

    def _build_sensors(self) -> None:
        frame = tk.Frame(self.sensors_tab, bg=self.BG, padx=8, pady=8)
        frame.pack(fill=tk.BOTH, expand=True)
        self.sensor_tree = ttk.Treeview(
            frame,
            columns=("sensor", "reading", "status"),
            show="headings",
            style="Mobile.Treeview",
        )
        self.sensor_tree.heading("sensor", text="SENSOR / VALUE")
        self.sensor_tree.heading("reading", text="READING")
        self.sensor_tree.heading("status", text="STATUS")
        self.sensor_tree.column("sensor", width=190)
        self.sensor_tree.column("reading", width=115, anchor="e")
        self.sensor_tree.column("status", width=75, anchor="center")
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.sensor_tree.yview)
        self.sensor_tree.configure(yscrollcommand=scrollbar.set)
        self.sensor_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.sensor_tree.tag_configure("ok", foreground=self.GREEN)
        self.sensor_tree.tag_configure("fault", foreground=self.RED)

    def _build_energy(self) -> None:
        overview = self._card(self.energy_tab, fill=tk.X, padx=8, pady=(8, 5))
        self.energy_labels: dict[str, tk.Label] = {}
        for row, (name, label) in enumerate((
            ("KW", "Live power"),
            ("KWH", "AC energy"),
            ("COST", "Estimated AC cost"),
            ("TOTAL_POWER_W", "Total watts"),
            ("COMPRESSOR_RUNTIME_S", "Compressor runtime"),
        )):
            tk.Label(
                overview, text=label, bg=self.CARD, fg=self.MUTED,
                font=("Segoe UI", 10),
            ).grid(row=row, column=0, sticky="w", pady=7)
            value = tk.Label(
                overview, text="--", bg=self.CARD, fg=self.TEXT,
                font=("Segoe UI", 11, "bold"),
            )
            value.grid(row=row, column=1, sticky="e", pady=7)
            overview.columnconfigure(1, weight=1)
            self.energy_labels[name] = value

        tariff = self._card(self.energy_tab, fill=tk.X, padx=8, pady=5)
        tk.Label(
            tariff, text="ACTIVE BILLING", bg=self.CARD, fg=self.CYAN,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")
        self.tariff_status_label = tk.Label(
            tariff, text="", bg=self.CARD, fg=self.TEXT,
            justify=tk.LEFT, anchor="w", font=("Segoe UI", 10),
        )
        self.tariff_status_label.pack(fill=tk.X, pady=(7, 0))

    def _setting_row(
        self,
        parent: tk.Misc,
        row: int,
        label: str,
        variable: tk.Variable,
        values: tuple[str, ...] | None = None,
    ) -> tk.Widget:
        tk.Label(
            parent, text=label, bg=self.CARD, fg=self.MUTED,
            font=("Segoe UI", 9),
        ).grid(row=row, column=0, sticky="w", pady=5)
        if values is None:
            widget: tk.Widget = ttk.Entry(parent, textvariable=variable, width=22)
        else:
            widget = ttk.Combobox(
                parent, textvariable=variable, values=values,
                state="readonly", width=20,
            )
        widget.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=5)
        parent.columnconfigure(1, weight=1)
        return widget

    def _build_settings(self) -> None:
        canvas = tk.Canvas(self.settings_tab, bg=self.BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.settings_tab, orient=tk.VERTICAL, command=canvas.yview)
        content = tk.Frame(canvas, bg=self.BG)
        content.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.create_window((0, 0), window=content, anchor="nw", width=420)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        billing = self._card(content, fill=tk.X, padx=8, pady=(8, 5))
        tk.Label(
            billing, text="BILLING & DISPLAY", bg=self.CARD, fg=self.CYAN,
            font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        country_combo = self._setting_row(
            billing, 1, "Country", self.country_var,
            tuple(self.COUNTRY_CONFIG),
        )
        self.tariff_combo = self._setting_row(
            billing, 2, "Tariff profile", self.tariff_var,
            self._profiles_for_country(self.country_var.get()),
        )
        tk.Label(
            billing, text="Currency", bg=self.CARD, fg=self.MUTED,
            font=("Segoe UI", 9),
        ).grid(row=3, column=0, sticky="w", pady=5)
        self.currency_value_label = tk.Label(
            billing, textvariable=self.currency_var, bg=self.CARD,
            fg=self.TEXT, font=("Segoe UI", 10, "bold"), anchor="e",
        )
        self.currency_value_label.grid(row=3, column=1, sticky="ew", padx=(10, 0), pady=5)
        self._setting_row(billing, 4, "Monthly base energy (kWh)", self.base_kwh_var)
        self._setting_row(billing, 5, "Temperature display", self.temperature_unit, ("°C", "°F"))
        country_combo.bind("<<ComboboxSelected>>", lambda _event: self._country_changed())
        self.tariff_combo.bind("<<ComboboxSelected>>", lambda _event: self._tariff_changed())

        options = self._card(content, fill=tk.X, padx=8, pady=5)
        tk.Label(
            options, text="LOCATION & NOTIFICATIONS", bg=self.CARD, fg=self.CYAN,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))
        location_row = tk.Frame(options, bg=self.CARD)
        location_row.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            location_row, text="Location", bg=self.CARD, fg=self.MUTED,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)
        ttk.Combobox(
            location_row, textvariable=self.location_var,
            values=self.LOCATION_CHOICES, state="readonly", width=16,
        ).pack(side=tk.RIGHT)
        tk.Checkbutton(
            options,
            text="Alarm and trip notifications",
            variable=self.notifications_enabled,
            bg=self.CARD,
            fg=self.TEXT,
            selectcolor=self.CARD_2,
            activebackground=self.CARD,
            activeforeground=self.TEXT,
        ).pack(anchor="w")
        tk.Button(
            content,
            text="APPLY SETTINGS",
            command=self._apply_settings,
            bg="#167da3",
            fg="white",
            activebackground="#1d98c4",
            activeforeground="white",
            relief=tk.FLAT,
            font=("Segoe UI", 11, "bold"),
            pady=10,
        ).pack(fill=tk.X, padx=8, pady=(7, 14))

    def _build_events(self) -> None:
        frame = tk.Frame(self.events_tab, bg=self.BG, padx=8, pady=8)
        frame.pack(fill=tk.BOTH, expand=True)
        self.event_tree = ttk.Treeview(
            frame,
            columns=("time", "type", "state", "event", "reason"),
            show="headings",
            style="Mobile.Treeview",
        )
        for name, label, width in (
            ("time", "TIME", 75), ("type", "TYPE", 55),
            ("state", "STATE", 65), ("event", "EVENT", 145),
            ("reason", "REASON", 300),
        ):
            self.event_tree.heading(name, text=label)
            self.event_tree.column(name, width=width, stretch=(name == "reason"))
        scroll_y = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.event_tree.yview)
        scroll_x = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=self.event_tree.xview)
        self.event_tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        self.event_tree.grid(row=0, column=0, sticky="nsew")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

    def _build_footer(self) -> None:
        self.footer_label = tk.Label(
            self,
            text="",
            bg="#0b1d2a",
            fg=self.MUTED,
            font=("Consolas", 9),
            pady=6,
        )
        self.footer_label.pack(fill=tk.X)

    @classmethod
    def _country_for_profile(cls, profile: str) -> str:
        for country, config in cls.COUNTRY_CONFIG.items():
            if profile in config["profiles"]:
                return country
        return "Saudi Arabia"

    @classmethod
    def _profiles_for_country(cls, country: str) -> tuple[str, ...]:
        config = cls.COUNTRY_CONFIG.get(country, cls.COUNTRY_CONFIG["Saudi Arabia"])
        return tuple(config["profiles"])

    @classmethod
    def _currency_for_country(cls, country: str) -> str:
        config = cls.COUNTRY_CONFIG.get(country, cls.COUNTRY_CONFIG["Saudi Arabia"])
        return str(config["currency"])

    @classmethod
    def _currency_for_profile(cls, profile: str) -> str:
        return cls._currency_for_country(cls._country_for_profile(profile))

    def _current_location(self) -> str:
        if bool(self.model.signals["LOCATION_AWAY"].value):
            return "AWAY"
        if bool(self.model.signals["LOCATION_IN_ZONE"].value):
            return "IN ZONE"
        return "HOME"

    def _country_changed(self) -> None:
        country = self.country_var.get()
        profiles = self._profiles_for_country(country)
        self.tariff_combo.configure(values=profiles)
        if self.tariff_var.get() not in profiles:
            self.tariff_var.set(profiles[0])
        self.currency_var.set(self._currency_for_country(country))

    def _tariff_changed(self) -> None:
        self.currency_var.set(self._currency_for_country(self.country_var.get()))

    def _apply_location(self) -> None:
        location = self.location_var.get()
        self.model.signals["LOCATION_HOME"].value = location == "HOME"
        self.model.signals["LOCATION_IN_ZONE"].value = location == "IN ZONE"
        self.model.signals["LOCATION_AWAY"].value = location == "AWAY"

    def _apply_settings(self) -> None:
        try:
            base_kwh = validate_signal_value(
                "MONTHLY_BASE_KWH", float(self.base_kwh_var.get()),
            )
        except ValueError as exc:
            messagebox.showerror("Invalid Settings", str(exc), parent=self)
            return

        country = self.country_var.get()
        allowed_profiles = self._profiles_for_country(country)
        profile = self.tariff_var.get()
        if profile not in allowed_profiles:
            profile = allowed_profiles[0]
            self.tariff_var.set(profile)
        self.currency_var.set(self._currency_for_country(country))
        self.model.signals["TARIFF_PROFILE"].value = profile
        self.model.signals["MONTHLY_BASE_KWH"].value = base_kwh
        self._apply_location()
        self._commit()
        messagebox.showinfo("Settings", "Mobile settings applied.", parent=self)

    def _apply_quick_commands(self) -> None:
        self.model.signals["NORMAL_MODE"].value = self.mode_var.get()
        self.model.signals["NORMAL_FAN"].value = self.fan_var.get()
        smart = bool(self.smart_var.get())
        self.model.signals["SMART_MODE"].value = smart
        self.model.signals["LOGIC_BYPASS"].value = not smart
        self.owner.control_mode.set("SMART" if smart else "BYPASS")
        self._commit()

    def _toggle_power(self) -> None:
        if bool(self.model.signals["AC_RUN_COMMAND"].value):
            self.owner.stop_ac()
        else:
            if not self.owner.running:
                self.owner.start()
            self.owner.start_ac()

    def _change_setpoint(self, delta: float) -> None:
        signal = self.model.signals["NORMAL_SETPOINT"]
        signal.value = min(30.0, max(16.0, float(signal.value) + delta))
        self._commit()

    def _commit(self) -> None:
        self.owner.dirty = True
        self.model.execute_scan(0.01)
        self.owner._capture_monitoring()
        self.owner._refresh()

    def _display_reading(self, name: str, digits: int = 1) -> str:
        signal = self.model.signals.get(name)
        if signal is None:
            return "--"
        if isinstance(signal.value, bool):
            return "ON" if signal.value else "OFF"
        try:
            value = float(signal.value)
            unit = signal.unit
            if unit == "°C" and self.temperature_unit.get() == "°F":
                value = (
                    value * 9.0 / 5.0
                    if name in {"DELTA_T", "SUPERHEAT", "SH_DEVIATION"}
                    else value * 9.0 / 5.0 + 32.0
                )
                unit = "°F"
            return f"{value:.{digits}f} {unit}".strip()
        except (TypeError, ValueError):
            return str(signal.value)

    def _sensor_status(self, name: str) -> str:
        if name == "SUCTION_PRESSURE":
            return "TRIP" if bool(self.model.signals["LOW_PRESSURE_TRIP"].value) else "OK"
        if name == "DISCHARGE_PRESSURE":
            return "TRIP" if bool(self.model.signals["HIGH_PRESSURE_TRIP"].value) else "OK"
        if name == "DISCHARGE_TEMP":
            return "TRIP" if bool(self.model.signals["HIGH_DISCHARGE_TEMP_TRIP"].value) else "OK"
        if name == "SUPPLY_AIR_TEMP":
            return "TRIP" if bool(self.model.signals["ANTI_FREEZE_TRIP"].value) else "OK"
        if name == "CURRENT":
            return "TRIP" if bool(self.model.signals["OVERCURRENT_TRIP"].value) else "OK"
        return "FAULT" if bool(self.model.signals["SENSOR_FAULT_ALARM"].value) else "OK"

    @staticmethod
    def _power_button_presentation(ac_on: bool) -> tuple[str, str]:
        """Return the next operator action, not a duplicate state label."""
        return (
            ("POWER OFF", "#4b2630")
            if ac_on
            else ("POWER ON", "#14764a")
        )

    def _refresh(self) -> None:
        if not self.winfo_exists():
            return
        ac_on = bool(self.model.signals["AC_RUN_COMMAND"].value)
        compressor = bool(self.model.signals["COMPRESSOR_RUNNING"].value)
        mode = str(self.model.signals["ACTIVE_MODE"].value)
        self.home_mode_label.configure(text=mode.replace("_", " "))
        self.home_room_label.configure(text=self._display_reading("ROOM_TEMP"))
        self.home_detail_label.configure(
            text=(
                f"Humidity {self._display_reading('HUMIDITY', 0)}   •   "
                f"Location {self._current_location()}"
            )
        )
        self.setpoint_label.configure(text=self._display_reading("NORMAL_SETPOINT", 0))
        power_text, power_color = self._power_button_presentation(ac_on)
        self.power_button.configure(
            text=power_text,
            bg=power_color,
        )
        active_events = [
            label for name, (label, _kind) in self.owner.ALARM_TRIP_HISTORY_SIGNALS.items()
            if bool(self.model.signals.get(name) and self.model.signals[name].value)
        ]
        self.active_alarm_label.configure(
            text=(
                "⚠ " + " • ".join(active_events)
                if active_events else "✓ No active alarms or trips"
            ),
            fg=self.RED if active_events else self.GREEN,
        )

        filter_life = max(
            0.0, min(100.0, float(self.model.signals["FILTER_LIFE_PCT"].value)),
        )
        filter_color = (
            self.GREEN if filter_life >= 80.0
            else self.AMBER if filter_life >= 50.0
            else self.RED
        )
        self.filter_life_label.configure(
            text=f"{filter_life:.0f}%", fg=filter_color,
        )
        self.filter_life_progress["value"] = filter_life
        fan_power = float(self.model.signals["FAN_POWER"].value)
        baseline_power = float(
            self.model.signals["FILTER_LIFE_REFERENCE_W"].value,
        )
        actual_speed = str(self.model.signals["ACTUAL_FAN_SPEED"].value)
        if actual_speed in {"LOW", "MEDIUM", "HIGH"} and fan_power > 1.0:
            filter_detail = (
                f"{actual_speed}  •  Fan {fan_power:.0f} W  •  "
                f"Baseline {baseline_power:.0f} W  •  "
                f"Difference {fan_power - baseline_power:+.0f} W"
            )
        else:
            filter_detail = (
                "Last valid estimate retained  •  Updates whenever the fan runs"
            )
        self.filter_life_detail.configure(text=filter_detail)

        self.sensor_tree.delete(*self.sensor_tree.get_children())
        for name in self.SENSOR_SIGNALS:
            status = self._sensor_status(name)
            self.sensor_tree.insert(
                "", tk.END,
                values=(name.replace("_", " "), self._display_reading(name), status),
                tags=("fault" if status != "OK" else "ok",),
            )

        for name, label in self.energy_labels.items():
            label.configure(text=self._display_reading(name, 2 if name in {"KW", "KWH", "COST"} else 0))
        profile = str(self.model.signals["TARIFF_PROFILE"].value)
        self.tariff_status_label.configure(
            text=(
                f"{profile}\n"
                f"Country: {self._country_for_profile(profile)}   •   "
                f"Currency: {self._currency_for_profile(profile)}"
            )
        )

        self.event_tree.delete(*self.event_tree.get_children())
        for event in reversed(self.owner.event_log.alarm_history):
            self.event_tree.insert(
                "", tk.END,
                values=(
                    event.program_time, event.event_type, event.state,
                    event.display_name, event.reason,
                ),
            )
        self.footer_label.configure(
            text=(
                f"SIM {self.owner._format_program_clock(self.owner.simulated_elapsed_s)}   |   "
                f"{'COMPRESSOR ON' if compressor else 'COMPRESSOR OFF'}"
            )
        )
        self.after(500, self._refresh)

    def close(self) -> None:
        self.owner._mobile_app = None
        self.destroy()
