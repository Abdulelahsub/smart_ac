"""Tkinter application and interactive FBD diagram editor."""

from __future__ import annotations

import json
import tkinter as tk
from math import isfinite
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Optional

from function_blocks import (
    TAG_BLOCK_HEIGHT,
    TAG_BLOCK_WIDTH,
    BlockKind,
    DataType,
    FBDBlock,
    Signal,
)
from logic_model import LogicModel
from event_log import EventLog
from excel_export import export_readings_xlsx
from embedded_layout import EMBEDDED_LAYOUT
from project_io import load_project, save_project_atomic
from validation import parse_typed_value, validate_signal_value

class FBDApp(tk.Tk):
    BG = "#d9d9d9"
    GRID = "#c4c4c4"
    BLOCK = "#f9f9f9"
    BLOCK_ACTIVE = "#d8f3dc"
    BLOCK_ALARM = "#ffd6d6"
    BORDER = "#252525"
    WIRE_OFF = "#d32f2f"
    WIRE_ON = "#1b9e3e"
    WIRE_ANALOG = "#455a64"
    HEADER = "#444444"
    TAG_BLOCK_WIDTH = TAG_BLOCK_WIDTH
    TAG_BLOCK_HEIGHT = TAG_BLOCK_HEIGHT
    ALARM_TRIP_HISTORY_SIGNALS: dict[str, tuple[str, str]] = {
        "FATAL_TRIP": ("Fatal Safety Trip", "TRIP"),
        "WATER_TRIP": ("Drain Water-Level Trip", "TRIP"),
        "LOW_PRESSURE_TRIP": ("Low Suction Pressure", "TRIP"),
        "HIGH_PRESSURE_TRIP": ("High Discharge Pressure", "TRIP"),
        "OVERCURRENT_TRIP": ("Compressor Overcurrent", "TRIP"),
        "HIGH_DISCHARGE_TEMP_TRIP": ("High Discharge Temperature", "TRIP"),
        "ANTI_FREEZE_TRIP": ("Indoor Coil Anti-Freeze", "TRIP"),
        "SENSOR_FAULT_ALARM": ("Sensor Plausibility Fault", "ALARM"),
        "LOW_REFRIG_ALARM": ("Low Refrigerant", "ALARM"),
        "CLEAN_FILTER_ALARM": ("Dirty Filter", "ALARM"),
        "DOOR_WINDOW_ALARM": ("Door / Window Open", "ALARM"),
        "DRAIN_ALARM": ("Drain Level Alarm", "ALARM"),
    }

    def __init__(self) -> None:
        super().__init__()
        self.title("Smart AC")
        self.geometry("1500x900")
        self.minsize(1100, 700)

        self.model = LogicModel()
        self.running = False
        self.dirty = False
        self.app_dir = Path(__file__).resolve().parent
        self.logs_dir = self.app_dir / "logs"
        self.event_log = EventLog(
            alarm_history_limit=20,
            history_file=self.logs_dir / "alarm_trip_history.json",
        )
        self.simulated_elapsed_s = 0.0
        # Historian cadence is based on simulated program time, not wall time.
        self.reading_interval_sim_s = 300.0
        self.last_reading_simulated_s: Optional[float] = None
        # Exact next boundary in program time: 00:00, 00:05, 00:10, ...
        self.next_reading_simulated_s = 0.0
        self._dashboard: Optional[tk.Toplevel] = None
        self._hvac_frontend: Optional[tk.Toplevel] = None
        self._mobile_app: Optional[tk.Toplevel] = None
        self._alarm_history_window: Optional[tk.Toplevel] = None
        self.current_page = tk.StringVar(value="Calculations")
        self.scan_ms = 250

        # Simulation speed is a multiplier:
        # 10x = one real second advances ten simulated seconds.
        self.speed_choices = (1, 2, 5, 10, 20, 30, 60)
        self.speed = tk.DoubleVar(value=10.0)

        self.zoom_choices = (25, 50, 75, 100, 125, 150, 200)
        self.zoom_percent = tk.IntVar(value=100)

        # Smart-control selector. Safety trips still override LOGIC BYPASS.
        self.control_mode = tk.StringVar(value="SMART")

        # Normal startup is SIMULATION MODE. Editing tools and canvas editing
        # are exposed only after the user enters EDIT MODE.
        self.edit_mode = tk.BooleanVar(value=False)

        # User-editable wire waypoints:
        # connection_id -> [(x, y), ...]
        self.wire_routes: dict[str, list[tuple[float, float]]] = {}
        self.connection_geometry: dict[str, dict[str, Any]] = {}

        self.selected_wire_id: Optional[str] = None
        self.selected_block: Optional[FBDBlock] = None
        self.selected_blocks: list[FBDBlock] = []
        self.drag_wire_point: Optional[tuple[str, int]] = None
        self.drag_connection_source: Optional[FBDBlock] = None
        self.drag_connection_target: Optional[tuple[FBDBlock, int]] = None
        self.connection_preview_item: Optional[int] = None
        self.resize_block: Optional[FBDBlock] = None
        self.drag_block: Optional[FBDBlock] = None
        self.drag_offset = (0, 0)
        self.resize_origin = (0.0, 0.0, 0, 0)
        self.drag_group_origins: dict[str, tuple[int, int]] = {}
        self.drag_start = (0.0, 0.0)
        self.marquee_start: Optional[tuple[float, float]] = None
        self.marquee_current: Optional[tuple[float, float]] = None
        self.marquee_additive = False
        self.marquee_initial_selection: list[FBDBlock] = []
        self.snap_guides: list[tuple[str, float]] = []
        self._interactive_changed = False
        self._pending_undo_snapshot: Optional[dict[str, Any]] = None
        self._undo_stack: list[dict[str, Any]] = []
        self._undo_limit = 50

        # The shipped defaults stay in code; user work is saved separately.
        self.projects_dir = self.app_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir = self.app_dir / "exports"
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.layout_file = self.projects_dir / "smart_ac_user_project_v12_embedded.json"

        self._app_icon = self._make_ac_icon()
        self.iconphoto(True, self._app_icon)

        self.icon_file = self.app_dir / "assets" / "smart_ac_icon.ico"
        if self.icon_file.exists():
            try:
                self.iconbitmap(default=str(self.icon_file))
            except tk.TclError:
                pass

        self._apply_embedded_layout()
        self._load_layout(silent=True)
        self._sync_control_mode_from_signals()

        self._create_menu()
        self._create_toolbar()
        self._create_body()
        self._create_statusbar()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind(
            "<Delete>",
            lambda _event: self._delete_selected_item(),
        )
        self.bind("<Control-plus>", lambda _event: self.zoom_in())
        self.bind("<Control-minus>", lambda _event: self.zoom_out())
        self.bind("<Control-z>", lambda _event: self.undo_last_edit())
        self.bind("<Escape>", lambda _event: self._cancel_marquee_selection())
        self.bind("<Left>", lambda event: self._arrow_nudge(event, -1, 0))
        self.bind("<Right>", lambda event: self._arrow_nudge(event, 1, 0))
        self.bind("<Up>", lambda event: self._arrow_nudge(event, 0, -1))
        self.bind("<Down>", lambda event: self._arrow_nudge(event, 0, 1))
        self._draw_page()
        self._refresh()
        self.after(self.scan_ms, self._loop)
        # The image-based HVAC operating screen is the normal landing view.
        # The FBD editor remains available from the front-end toolbar.
        self._startup_frontend_after_id = self.after(
            180, self._open_startup_frontend,
        )

    def _make_ac_icon(self) -> tk.PhotoImage:
        """Create a simple air-conditioner icon using only Tkinter."""
        img = tk.PhotoImage(width=64, height=64)
        img.put("#f2f2f2", to=(0, 0, 64, 64))
        img.put("#1976d2", to=(8, 13, 56, 38))
        img.put("#eaf4ff", to=(11, 16, 53, 34))
        img.put("#0d47a1", to=(12, 33, 52, 37))
        img.put("#43a047", to=(43, 20, 49, 25))
        for x in range(15, 50, 5):
            img.put("#90caf9", to=(x, 35, x + 2, 43))
        for x in (18, 30, 42):
            img.put("#29b6f6", to=(x, 43, x + 3, 55))
            img.put("#29b6f6", to=(x - 3, 51, x + 6, 54))
        return img

    def _layout_payload(self) -> dict[str, Any]:
        pages: dict[str, list[dict[str, Any]]] = {}
        for page, blocks in self.model.blocks_by_page.items():
            pages[page] = [
                {
                    "block_id": block.block_id,
                    "x": block.x,
                    "y": block.y,
                    "w": block.w,
                    "h": block.h,
                    "display_inputs": self.model.visual_inputs(block),
                }
                for block in blocks
            ]

        wire_routes = {
            connection_id: [[float(x), float(y)] for x, y in points]
            for connection_id, points in self.wire_routes.items()
        }

        return {
            "version": 5,
            "current_page": self.current_page.get(),
            "simulation_speed": float(self.speed.get()),
            "zoom_percent": int(self.zoom_percent.get()),
            "logic_definition": self.model.export_definition(),
            "pages": pages,
            "wire_routes": wire_routes,
        }

    def _snapshot_state(self) -> dict[str, Any]:
        return json.loads(json.dumps(self._layout_payload()))

    @staticmethod
    def _saved_FLAG_matches_definition(
        logic_definition: Any,
        page: str,
        saved: dict[str, Any],
        block: FBDBlock,
    ) -> bool:
        """Reject stale FLAG coordinates whose id now names another tag."""
        if block.kind != BlockKind.FLAG:
            return True
        if not isinstance(logic_definition, dict):
            return False
        pages = logic_definition.get("pages", {})
        if not isinstance(pages, dict):
            return False
        old_block = next(
            (
                item for item in pages.get(page, [])
                if isinstance(item, dict)
                and item.get("block_id") == saved.get("block_id")
            ),
            None,
        )
        return bool(
            old_block
            and old_block.get("kind") == BlockKind.FLAG.value
            and old_block.get("parameter") == block.parameter
        )

    def _apply_embedded_layout(self) -> None:
        """Apply the code-native default without replacing current logic."""
        pages = EMBEDDED_LAYOUT.get("pages", {})
        for page, saved_blocks in pages.items():
            existing = {
                block.block_id: block
                for block in self.model.blocks_by_page.get(page, [])
            }
            for saved in saved_blocks:
                block = existing.get(saved.get("block_id"))
                if block is None:
                    continue
                block.x = int(saved.get("x", block.x))
                block.y = int(saved.get("y", block.y))
                block.w = max(70, int(saved.get("w", block.w)))
                block.h = max(40, int(saved.get("h", block.h)))
                visual_inputs = saved.get("display_inputs")
                if (
                    isinstance(visual_inputs, list)
                    and sorted(visual_inputs) == sorted(block.inputs)
                ):
                    block.display_inputs = list(visual_inputs)
        self.model.resolve_FLAG_layout_overlaps()
        self.wire_routes = {
            str(connection_id): [
                (float(point[0]), float(point[1]))
                for point in points
                if isinstance(point, (list, tuple)) and len(point) == 2
            ]
            for connection_id, points in EMBEDDED_LAYOUT.get("wire_routes", {}).items()
            if isinstance(points, list)
        }

    def _update_undo_button(self) -> None:
        button = getattr(self, "undo_button", None)
        if button is not None:
            button.configure(state=(tk.NORMAL if self._undo_stack else tk.DISABLED))

    def _push_undo_snapshot(self, snapshot: Optional[dict[str, Any]] = None) -> None:
        self._undo_stack.append(snapshot if snapshot is not None else self._snapshot_state())
        self.dirty = True
        if len(self._undo_stack) > self._undo_limit:
            self._undo_stack.pop(0)
        self._update_undo_button()

    def _apply_snapshot(self, payload: dict[str, Any]) -> None:
        logic_definition = payload.get("logic_definition")
        if isinstance(logic_definition, dict):
            self.model.import_definition(logic_definition)

        pages = payload.get("pages", {})
        for page, saved_blocks in pages.items():
            existing = {block.block_id: block for block in self.model.blocks_by_page.get(page, [])}
            for saved in saved_blocks:
                block = existing.get(saved.get("block_id"))
                if block is None:
                    continue
                if not self._saved_FLAG_matches_definition(
                    logic_definition, page, saved, block,
                ):
                    continue
                block.x = int(saved.get("x", block.x))
                block.y = int(saved.get("y", block.y))
                block.w = max(70, int(saved.get("w", block.w)))
                block.h = max(40, int(saved.get("h", block.h)))
                visual_inputs = saved.get("display_inputs")
                if isinstance(visual_inputs, list) and sorted(visual_inputs) == sorted(block.inputs):
                    block.display_inputs = list(visual_inputs)

        self.model.resolve_FLAG_layout_overlaps()

        self.wire_routes = {}
        for connection_id, points in payload.get("wire_routes", {}).items():
            if not isinstance(points, list):
                continue
            valid = []
            for point in points:
                if isinstance(point, list) and len(point)==2 and all(isinstance(v,(int,float)) for v in point):
                    valid.append((float(point[0]), float(point[1])))
            if valid:
                self.wire_routes[str(connection_id)] = valid

        speed = payload.get("simulation_speed")
        if isinstance(speed,(int,float)):
            self.speed.set(float(min(self.speed_choices, key=lambda c: abs(float(c)-float(speed)))))
        zoom = payload.get("zoom_percent")
        if isinstance(zoom,(int,float)):
            self.zoom_percent.set(int(min(self.zoom_choices, key=lambda c: abs(float(c)-float(zoom)))))
        saved_page = payload.get("current_page")
        if saved_page in self.model.blocks_by_page:
            self.current_page.set(saved_page)

        self.selected_block = None
        self.selected_blocks = []
        self.selected_wire_id = None
        self.marquee_start = None
        self.marquee_current = None
        self.marquee_initial_selection = []
        self.snap_guides = []
        self.drag_block = None
        self.drag_group_origins = {}
        self.drag_wire_point = None
        self.drag_connection_source = None
        self.drag_connection_target = None
        self.connection_preview_item = None
        self.resize_block = None
        self._pending_undo_snapshot = None
        self._interactive_changed = False
        self._sync_control_mode_from_signals()
        self._draw_page()

    def undo_last_edit(self) -> None:
        if not self.edit_mode.get() or not self._undo_stack:
            return
        snapshot = self._undo_stack.pop()
        self._apply_snapshot(snapshot)
        self._update_undo_button()
        self.dirty = True
        self.status.configure(text="Undo completed")

    def save_layout(self, show_message: bool = False, path: Optional[Path] = None) -> bool:
        target = path or self.layout_file
        try:
            save_project_atomic(target, self._layout_payload(), backup=True)
        except (OSError, TypeError, ValueError) as exc:
            messagebox.showerror("Save Layout", f"Could not save layout:\n{exc}")
            return False
        self.layout_file = target
        self.dirty = False
        self.status.configure(text=f"Project saved: {target.name}")
        if show_message:
            messagebox.showinfo("Save Project", f"Saved safely to:\n{target}")
        self.event_log.add(f"Project saved: {target.name}")
        return True

    def save_layout_as(self) -> None:
        selected = filedialog.asksaveasfilename(
            title="Save Smart AC Project As",
            defaultextension=".json",
            filetypes=(("Smart AC project", "*.json"), ("All files", "*.*")),
            initialfile=self.layout_file.name,
            initialdir=str(self.projects_dir),
            parent=self,
        )
        if selected:
            self.save_layout(show_message=True, path=Path(selected))

    def _load_layout(self, silent: bool = False) -> None:
        if not self.layout_file.exists():
            return
        try:
            payload = load_project(self.layout_file)

            logic_definition = payload.get("logic_definition")
            if isinstance(logic_definition, dict):
                self.model.import_definition(logic_definition)

            pages = payload.get("pages", {})
            for page, saved_blocks in pages.items():
                existing = {
                    block.block_id: block
                    for block in self.model.blocks_by_page.get(page, [])
                }
                for saved in saved_blocks:
                    block = existing.get(saved.get("block_id"))
                    if block is None:
                        continue
                    if not self._saved_FLAG_matches_definition(
                        logic_definition, page, saved, block,
                    ):
                        continue
                    block.x = int(saved.get("x", block.x))
                    block.y = int(saved.get("y", block.y))
                    block.w = max(70, int(saved.get("w", block.w)))
                    block.h = max(40, int(saved.get("h", block.h)))

                    saved_display_inputs = saved.get("display_inputs")
                    if (
                        isinstance(saved_display_inputs, list)
                        and sorted(saved_display_inputs) == sorted(block.inputs)
                    ):
                        # Visual order only. `block.inputs` is never changed.
                        block.display_inputs = list(saved_display_inputs)

            self.model.resolve_FLAG_layout_overlaps()

            loaded_routes = payload.get("wire_routes", {})
            if isinstance(loaded_routes, dict):
                self.wire_routes = {}
                for connection_id, points in loaded_routes.items():
                    if not isinstance(points, list):
                        continue
                    valid_points: list[tuple[float, float]] = []
                    for point in points:
                        if (
                            isinstance(point, list)
                            and len(point) == 2
                            and all(isinstance(value, (int, float)) for value in point)
                        ):
                            valid_points.append((float(point[0]), float(point[1])))
                    if valid_points:
                        self.wire_routes[str(connection_id)] = valid_points

            speed = payload.get("simulation_speed")
            if isinstance(speed, (int, float)):
                nearest = min(
                    self.speed_choices,
                    key=lambda choice: abs(float(choice) - float(speed)),
                )
                self.speed.set(float(nearest))

            zoom = payload.get("zoom_percent")
            if isinstance(zoom, (int, float)):
                nearest_zoom = min(
                    self.zoom_choices,
                    key=lambda choice: abs(float(choice) - float(zoom)),
                )
                self.zoom_percent.set(int(nearest_zoom))

            saved_page = payload.get("current_page")
            if saved_page in self.model.blocks_by_page:
                self.current_page.set(saved_page)

            self._sync_control_mode_from_signals()
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            if not silent:
                messagebox.showerror("Load Layout", f"Could not load layout:\n{exc}")

    def load_layout(self) -> None:
        selected = filedialog.askopenfilename(
            title="Open Smart AC Project",
            filetypes=(("Smart AC project", "*.json"), ("All files", "*.*")),
            initialdir=str(self.projects_dir),
            parent=self,
        )
        if not selected:
            return
        snapshot = self._snapshot_state()
        previous = self.layout_file
        self.layout_file = Path(selected)
        try:
            payload = load_project(self.layout_file)
            self._apply_snapshot(payload)
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            self.layout_file = previous
            messagebox.showerror("Load Project", f"Could not load project:\n{exc}")
            return
        self._push_undo_snapshot(snapshot)
        self.dirty = False
        self.status.configure(text=f"Project loaded: {self.layout_file.name}")
        self.event_log.add(f"Project loaded: {self.layout_file.name}")

    def reset_layout(self) -> None:
        if not messagebox.askyesno("Reset Layout", "Reset all block positions and input order to defaults?"):
            return
        snapshot = self._snapshot_state()
        fresh_model = LogicModel()
        for page, fresh_blocks in fresh_model.blocks_by_page.items():
            current = {
                block.block_id: block
                for block in self.model.blocks_by_page.get(page, [])
            }
            for fresh in fresh_blocks:
                block = current.get(fresh.block_id)
                if block is None:
                    continue
                block.x = fresh.x
                block.y = fresh.y
                block.w = fresh.w
                block.h = fresh.h
                block.inputs = list(fresh.inputs)
                block.display_inputs = list(fresh.display_inputs)

        self.wire_routes.clear()
        self.selected_wire_id = None
        self.selected_block = None
        self.selected_blocks = []
        self.speed.set(10.0)
        self.zoom_percent.set(100)
        self._apply_embedded_layout()
        self._draw_page()
        self._push_undo_snapshot(snapshot)
        self.status.configure(text="Default layout restored")

    def _on_close(self) -> None:
        if self.dirty:
            answer = messagebox.askyesnocancel(
                "Unsaved Changes",
                "Save changes before closing?",
                parent=self,
            )
            if answer is None:
                return
            if answer and not self.save_layout(show_message=False):
                return
        self.destroy()

    def edit_connections(self, block: Optional[FBDBlock] = None) -> None:
        if block is None:
            page = self.current_page.get()
            candidates = [
                block
                for block in self.model.blocks_by_page[page]
                if len(block.inputs) >= 2
            ]
            if not candidates:
                messagebox.showinfo("Edit Connections", "No multi-input block is available on this page.")
                return
            selected = simpledialog.askstring(
                "Edit Connections",
                "Enter Block ID:\n\n" + "\n".join(f"{b.block_id}  |  {b.title}" for b in candidates),
                parent=self,
            )
            if not selected:
                return
            selected_id = selected.strip().split()[0]
            block = next((b for b in candidates if b.block_id == selected_id), None)
            if block is None:
                messagebox.showerror("Edit Connections", "Block ID not found.")
                return

        if len(block.inputs) < 2:
            messagebox.showinfo("Edit Connections", "This block has fewer than two inputs.")
            return

        dialog = tk.Toplevel(self)
        dialog.title(f"Input Order - {block.block_id}")
        dialog.transient(self)
        dialog.grab_set()
        dialog.resizable(False, False)
        dialog.iconphoto(True, self._app_icon)

        ttk.Label(
            dialog,
            text=(
                "Visual terminal order only.\n"
                "Moving A/B does not change the equation or result."
            ),
        ).grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 6), sticky="w")

        listbox = tk.Listbox(dialog, width=38, height=max(5, min(12, len(block.inputs))), exportselection=False)
        listbox.grid(row=1, column=0, rowspan=5, padx=(12, 6), pady=6)

        for signal_name in self.model.visual_inputs(block):
            listbox.insert(tk.END, signal_name)

        def move(delta: int) -> None:
            selection = listbox.curselection()
            if not selection:
                return
            index = selection[0]
            new_index = max(0, min(listbox.size() - 1, index + delta))
            if new_index == index:
                return
            text = listbox.get(index)
            listbox.delete(index)
            listbox.insert(new_index, text)
            listbox.selection_set(new_index)
            listbox.activate(new_index)

        ttk.Button(dialog, text="Move Up", command=lambda: move(-1)).grid(row=1, column=1, padx=(6, 12), pady=(6, 3), sticky="ew")
        ttk.Button(dialog, text="Move Down", command=lambda: move(1)).grid(row=2, column=1, padx=(6, 12), pady=3, sticky="ew")
        ttk.Button(dialog, text="Move To Top", command=lambda: move(-999)).grid(row=3, column=1, padx=(6, 12), pady=3, sticky="ew")
        ttk.Button(dialog, text="Move To Bottom", command=lambda: move(999)).grid(row=4, column=1, padx=(6, 12), pady=3, sticky="ew")

        def apply_order() -> None:
            snapshot=self._snapshot_state()
            new_order=[listbox.get(index) for index in range(listbox.size())]
            if new_order != self.model.visual_inputs(block):
                block.display_inputs=new_order; self._push_undo_snapshot(snapshot); self._draw_page()
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.grid(row=6, column=0, columnspan=2, padx=12, pady=(6, 12), sticky="e")
        ttk.Button(buttons, text="Apply", command=apply_order).pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side=tk.LEFT, padx=4)

        listbox.selection_set(0)
        dialog.wait_window()

    def _find_block_by_id(self, block_id: str) -> Optional[FBDBlock]:
        for block in self.model.blocks_by_page[self.current_page.get()]:
            if block.block_id == block_id:
                return block
        return None

    def connect_blocks_dialog(self, destination: Optional[FBDBlock] = None) -> None:
        """Connect any page-local block output to a selected semantic input."""
        if not self.edit_mode.get():
            return
        page = self.current_page.get()
        blocks = self.model.blocks_by_page[page]
        destinations = [b for b in blocks if b.inputs and b.kind not in {BlockKind.INPUT, BlockKind.FLAG}]
        sources = [b for b in blocks if b.output and b.kind != BlockKind.OUTPUT]
        if not destinations or not sources:
            messagebox.showinfo("Connect Blocks", "This page needs a source output and a destination input.")
            return
        if destination not in destinations:
            destination = self.selected_block if self.selected_block in destinations else destinations[0]

        dialog = tk.Toplevel(self)
        dialog.title("Connect / Disconnect Blocks")
        dialog.transient(self); dialog.grab_set(); dialog.resizable(False, False)
        dialog.iconphoto(True, self._app_icon)
        destination_map = {f"{b.block_id} | {b.title}": b for b in destinations}
        source_map = {f"{b.block_id} | {b.title} → {self.model.display_signal_name(b.output or '')}": b for b in sources}
        destination_var = tk.StringVar(value=next(k for k,v in destination_map.items() if v is destination))
        pin_var = tk.StringVar()
        source_var = tk.StringVar(value=next(iter(source_map)))

        ttk.Label(dialog, text="Destination block:").grid(row=0,column=0,sticky="w",padx=12,pady=(12,5))
        destination_combo = ttk.Combobox(dialog,textvariable=destination_var,values=list(destination_map),state="readonly",width=52)
        destination_combo.grid(row=0,column=1,padx=12,pady=(12,5))
        ttk.Label(dialog, text="Destination input:").grid(row=1,column=0,sticky="w",padx=12,pady=5)
        pin_combo = ttk.Combobox(dialog,textvariable=pin_var,state="readonly",width=52)
        pin_combo.grid(row=1,column=1,padx=12,pady=5)
        ttk.Label(dialog, text="Source output:").grid(row=2,column=0,sticky="w",padx=12,pady=5)
        ttk.Combobox(dialog,textvariable=source_var,values=list(source_map),state="readonly",width=52).grid(row=2,column=1,padx=12,pady=5)

        def refresh_pins(*_args: Any) -> None:
            selected_block = destination_map[destination_var.get()]
            values = [
                f"IN{index + 1} | {self.model.display_signal_name(name)}"
                for index, name in enumerate(selected_block.inputs)
            ]
            pin_combo.configure(values=values)
            pin_var.set(values[0] if values else "")
        destination_combo.bind("<<ComboboxSelected>>", refresh_pins)
        refresh_pins()

        def selected_pin_index() -> int:
            return max(0, int(pin_var.get().split("|", 1)[0].strip()[2:]) - 1)

        def connect() -> None:
            snapshot = self._snapshot_state()
            dest = destination_map[destination_var.get()]
            source = source_map[source_var.get()]
            try:
                self.model.connect_blocks(page, source.block_id, dest.block_id, selected_pin_index())
            except ValueError as exc:
                messagebox.showerror("Connect Blocks", str(exc), parent=dialog); return
            self.wire_routes = {cid: pts for cid,pts in self.wire_routes.items() if f"|{dest.block_id}|" not in cid}
            self._push_undo_snapshot(snapshot); self.dirty=True; self.selected_block=dest
            self._draw_page(); dialog.destroy()

        def disconnect() -> None:
            snapshot = self._snapshot_state()
            dest = destination_map[destination_var.get()]
            self.model.disconnect_block_input(page, dest.block_id, selected_pin_index())
            self.wire_routes = {cid: pts for cid,pts in self.wire_routes.items() if f"|{dest.block_id}|" not in cid}
            self._push_undo_snapshot(snapshot); self.dirty=True; self.selected_block=dest
            self._draw_page(); dialog.destroy()

        buttons=ttk.Frame(dialog); buttons.grid(row=3,column=0,columnspan=2,sticky="e",padx=12,pady=(10,12))
        ttk.Button(buttons,text="CONNECT",command=connect).pack(side=tk.LEFT,padx=4)
        ttk.Button(buttons,text="DISCONNECT INPUT",command=disconnect).pack(side=tk.LEFT,padx=4)
        ttk.Button(buttons,text="CANCEL",command=dialog.destroy).pack(side=tk.LEFT,padx=4)
        dialog.wait_window()

    @staticmethod
    def _tag_value(tags: tuple[str, ...], prefix: str) -> Optional[str]:
        for tag in tags:
            if tag.startswith(prefix):
                return tag[len(prefix):]
        return None

    def _current_canvas_tags(self) -> tuple[str, ...]:
        items = self.canvas.find_withtag("current")
        if not items:
            return ()
        return self.canvas.gettags(items[-1])

    def _ensure_manual_route(self, connection_id: str) -> list[tuple[float, float]]:
        geometry = self.connection_geometry.get(connection_id)
        if geometry is None:
            raise KeyError(f"Connection not visible: {connection_id}")

        if connection_id not in self.wire_routes:
            self.wire_routes[connection_id] = list(geometry["waypoints"])
        return self.wire_routes[connection_id]

    def _add_wire_waypoint(
        self,
        connection_id: str,
        x: float,
        y: float,
    ) -> None:
        geometry = self.connection_geometry.get(connection_id)
        if geometry is None:
            return

        snapshot = self._snapshot_state()
        waypoints = self._ensure_manual_route(connection_id)
        path_points = geometry["path_points"]
        click = (x, y)

        # Insert close to the nearest displayed segment.
        nearest_segment = 0
        nearest_distance = float("inf")
        for index, (start, end) in enumerate(
            zip(path_points, path_points[1:])
        ):
            distance = self._distance_to_segment(click, start, end)
            if distance < nearest_distance:
                nearest_distance = distance
                nearest_segment = index

        # Each waypoint contributes up to two Manhattan segments.
        insert_index = min(
            len(waypoints),
            max(0, (nearest_segment + 1) // 2),
        )
        waypoints.insert(
            insert_index,
            (self._snap(x), self._snap(y)),
        )

        self.selected_wire_id = connection_id
        self._push_undo_snapshot(snapshot)
        self._draw_page()
        self.dirty = True

    def _remove_nearest_wire_waypoint(
        self,
        connection_id: str,
        x: float,
        y: float,
    ) -> None:
        geometry = self.connection_geometry.get(connection_id)
        if geometry is None:
            return

        snapshot = self._snapshot_state()
        waypoints = self._ensure_manual_route(connection_id)
        if not waypoints:
            return

        nearest_index = min(
            range(len(waypoints)),
            key=lambda index: (
                (waypoints[index][0] - x) ** 2
                + (waypoints[index][1] - y) ** 2
            ),
        )
        waypoints.pop(nearest_index)

        # An empty route returns to the normal automatic path.
        if not waypoints:
            self.wire_routes.pop(connection_id, None)

        self.selected_wire_id = connection_id
        self._push_undo_snapshot(snapshot)
        self._draw_page()
        self.dirty = True

    def _reset_wire_route(self, connection_id: str) -> None:
        if connection_id not in self.wire_routes:
            return
        snapshot = self._snapshot_state()
        self.wire_routes.pop(connection_id, None)
        self._push_undo_snapshot(snapshot)
        self.selected_wire_id = connection_id
        self._draw_page()
        self.dirty = True

    def _disconnect_visible_connection(self, connection_id: str) -> None:
        geometry = self.connection_geometry.get(connection_id)
        if geometry is None:
            return
        block = geometry["block"]
        signal_name = str(geometry["signal_name"])
        visual_index = int(geometry.get("input_index", 0))
        occurrence = sum(
            1 for name in self.model.visual_inputs(block)[: visual_index + 1]
            if name == signal_name
        )
        semantic_matches = [i for i,name in enumerate(block.inputs) if name == signal_name]
        if not semantic_matches:
            return
        semantic_index = semantic_matches[min(occurrence - 1, len(semantic_matches) - 1)]
        snapshot = self._snapshot_state()
        self.model.disconnect_block_input(self.current_page.get(), block.block_id, semantic_index)
        self.wire_routes.pop(connection_id, None)
        self.selected_wire_id = None
        self.selected_block = block
        self.selected_blocks = [block]
        self._push_undo_snapshot(snapshot)
        self.dirty = True
        self._draw_page()

    def resize_block_dialog(self, block: FBDBlock) -> None:
        if block.kind in {BlockKind.INPUT, BlockKind.OUTPUT, BlockKind.FLAG}:
            messagebox.showinfo(
                "Standard Block Size",
                "INPUT, OUTPUT, and FLAG blocks use the fixed standard size 185 x 60.",
                parent=self,
            )
            return
        dialog = tk.Toplevel(self)
        dialog.title(f"Resize Block - {block.block_id}")
        dialog.transient(self)
        dialog.grab_set()
        dialog.resizable(False, False)
        dialog.iconphoto(True, self._app_icon)

        width_var = tk.IntVar(value=block.w)
        height_var = tk.IntVar(value=block.h)

        ttk.Label(dialog, text="Width (70 - 500 px):").grid(
            row=0, column=0, padx=12, pady=(12, 5), sticky="w"
        )
        ttk.Spinbox(
            dialog,
            from_=70,
            to=500,
            textvariable=width_var,
            width=10,
        ).grid(row=0, column=1, padx=12, pady=(12, 5))

        ttk.Label(dialog, text="Height (40 - 300 px):").grid(
            row=1, column=0, padx=12, pady=5, sticky="w"
        )
        ttk.Spinbox(
            dialog,
            from_=40,
            to=300,
            textvariable=height_var,
            width=10,
        ).grid(row=1, column=1, padx=12, pady=5)

        def apply_size() -> None:
            try:
                block.w = max(70, min(500, int(width_var.get())))
                block.h = max(40, min(300, int(height_var.get())))
            except (TypeError, ValueError, tk.TclError):
                messagebox.showerror(
                    "Resize Block",
                    "Width and height must be valid numbers.",
                    parent=dialog,
                )
                return

            self.selected_block = block
            self._draw_page()
            self.dirty = True
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.grid(
            row=2,
            column=0,
            columnspan=2,
            padx=12,
            pady=(8, 12),
            sticky="e",
        )
        ttk.Button(buttons, text="Apply", command=apply_size).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.LEFT, padx=4
        )

        dialog.wait_window()

    def _available_signal_names(self) -> list[str]:
        return sorted(
            name
            for name in self.model.signals
            if not name.startswith(("REF_", "_"))
        )

    def _viewport_center_model(self) -> tuple[int, int]:
        factor = self.zoom_factor
        left = self.canvas.canvasx(0) / factor
        top = self.canvas.canvasy(0) / factor
        width = max(1, self.canvas.winfo_width()) / factor
        height = max(1, self.canvas.winfo_height()) / factor
        return int(left + width / 2), int(top + height / 2)

    @staticmethod
    def _parse_value(text: str, data_type: DataType) -> Any:
        return parse_typed_value(text, data_type)

    @staticmethod
    def _parameter_for_kind(
        kind: BlockKind,
        text: str,
        input_count: int,
    ) -> Any:
        raw = str(text).strip()
        if kind == BlockKind.FLAG:
            return raw
        if kind in {BlockKind.GT, BlockKind.LT, BlockKind.TON}:
            return float(raw or 0.0)
        if kind == BlockKind.DIV and input_count == 1:
            return float(raw or 1.0)
        return float(raw) if raw else None

    def add_block_dialog(self) -> None:
        if not self.edit_mode.get():
            return
        self._block_editor_dialog(None)

    def edit_selected_block(self) -> None:
        if not self.edit_mode.get():
            return

        block = self.selected_block
        if block is None:
            messagebox.showinfo(
                "Edit Block",
                "Select a block first.",
            )
            return

        if (
            block.protected
            or (
                block.kind == BlockKind.FLAG
                and not block.user_created
            )
        ):
            messagebox.showinfo(
                "Edit Block",
                "This FLAG is generated automatically. Edit its source or destination block instead.",
            )
            return

        if block.kind not in set(self.model.BLOCK_LIBRARY.values()):
            messagebox.showinfo(
                "Edit Block",
                "This is a special built-in block. It can be moved, resized, or deleted, but its internal formula is not editable from the basic block editor.",
            )
            return

        self._block_editor_dialog(block)

    def delete_selected_block(self) -> None:
        if not self.edit_mode.get(): return
        blocks=list(self.selected_blocks) or ([self.selected_block] if self.selected_block is not None else [])
        if not blocks:
            messagebox.showinfo("Delete Block","Select one or more blocks first."); return
        if any(b.protected or (b.kind==BlockKind.FLAG and not b.user_created) for b in blocks):
            messagebox.showinfo("Delete Block","Protected logic blocks cannot be deleted directly."); return
        if not messagebox.askyesno("Delete Blocks",f"Delete {len(blocks)} selected block(s)?"):
            return
        snapshot=self._snapshot_state(); page=self.current_page.get()
        for b in list(blocks): self.model.delete_block(page,b.block_id)
        deleted={b.block_id for b in blocks}
        self.wire_routes={cid:pts for cid,pts in self.wire_routes.items() if not any(f"|{bid}|" in cid for bid in deleted)}
        self.selected_block=None; self.selected_blocks=[]; self.selected_wire_id=None; self._push_undo_snapshot(snapshot); self._draw_page()

    def _delete_selected_item(self) -> None:
        if not self.edit_mode.get():
            return
        if self.selected_wire_id:
            self._disconnect_visible_connection(self.selected_wire_id)
            return
        self.delete_selected_block()


    def _block_editor_dialog(
        self,
        block: Optional[FBDBlock],
    ) -> None:
        editing = block is not None

        dialog = tk.Toplevel(self)
        dialog.title("Edit Logic Block" if editing else "Add Logic Block")
        dialog.transient(self)
        dialog.grab_set()
        dialog.geometry("760x560")
        dialog.minsize(700, 520)
        dialog.iconphoto(True, self._app_icon)

        form = ttk.Frame(dialog, padding=12)
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        signal_panel = ttk.Frame(dialog, padding=(0, 12, 12, 12))
        signal_panel.pack(side=tk.RIGHT, fill=tk.Y)

        kind_name = (
            next(
                (
                    name
                    for name, kind in self.model.BLOCK_LIBRARY.items()
                    if editing and block and kind == block.kind
                ),
                self.model.default_title(block.kind) if block else "SUB_REAL",
            )
        )
        kind_var = tk.StringVar(value=kind_name)
        title_var = tk.StringVar(
            value=block.title if block else kind_name
        )
        inputs_var = tk.StringVar(
            value=", ".join(
                (
                    name
                    if name.startswith(("FLAG_", "USER_REF_"))
                    else self.model.display_signal_name(name)
                )
                for name in (block.inputs if block else [])
            )
        )
        output_var = tk.StringVar(
            value=(
                block.output
                if block and block.output
                else ""
            )
        )
        parameter_var = tk.StringVar(
            value=(
                str(block.parameter)
                if block and block.parameter is not None
                else ""
            )
        )

        input_type_var = tk.StringVar(value=DataType.REAL.name)
        input_default_var = tk.StringVar(value="0.0")
        input_unit_var = tk.StringVar(value="")

        if block and block.kind == BlockKind.INPUT and block.output:
            signal = self.model.signals[block.output]
            input_type_var.set(signal.data_type.name)
            input_default_var.set(str(signal.value))
            input_unit_var.set(signal.unit)

        row = 0
        ttk.Label(form, text="Block type:").grid(
            row=row, column=0, sticky="w", pady=5
        )
        kind_combo = ttk.Combobox(
            form,
            textvariable=kind_var,
            values=list(self.model.BLOCK_LIBRARY),
            state="disabled" if editing else "readonly",
            width=34,
        )
        kind_combo.grid(row=row, column=1, sticky="ew", pady=5)

        row += 1
        ttk.Label(form, text="Title:").grid(
            row=row, column=0, sticky="w", pady=5
        )
        ttk.Entry(form, textvariable=title_var).grid(
            row=row, column=1, sticky="ew", pady=5
        )

        row += 1
        ttk.Label(form, text="Semantic inputs:").grid(
            row=row, column=0, sticky="nw", pady=5
        )
        inputs_entry = ttk.Entry(form, textvariable=inputs_var)
        inputs_entry.grid(row=row, column=1, sticky="ew", pady=5)

        row += 1
        ttk.Label(form, text="Output tag:").grid(
            row=row, column=0, sticky="w", pady=5
        )
        output_entry = ttk.Entry(form, textvariable=output_var)
        output_entry.grid(row=row, column=1, sticky="ew", pady=5)

        row += 1
        ttk.Label(form, text="Parameter / source tag:").grid(
            row=row, column=0, sticky="w", pady=5
        )
        parameter_entry = ttk.Entry(form, textvariable=parameter_var)
        parameter_entry.grid(row=row, column=1, sticky="ew", pady=5)

        separator = ttk.Separator(form, orient=tk.HORIZONTAL)
        row += 1
        separator.grid(row=row, column=0, columnspan=2, sticky="ew", pady=12)

        row += 1
        input_type_label = ttk.Label(form, text="INPUT data type:")
        input_type_label.grid(row=row, column=0, sticky="w", pady=5)
        input_type_combo = ttk.Combobox(
            form,
            textvariable=input_type_var,
            values=[item.name for item in DataType],
            state="readonly",
            width=20,
        )
        input_type_combo.grid(row=row, column=1, sticky="w", pady=5)

        row += 1
        input_default_label = ttk.Label(form, text="INPUT default value:")
        input_default_label.grid(row=row, column=0, sticky="w", pady=5)
        input_default_entry = ttk.Entry(
            form,
            textvariable=input_default_var,
        )
        input_default_entry.grid(row=row, column=1, sticky="ew", pady=5)

        row += 1
        input_unit_label = ttk.Label(form, text="INPUT unit:")
        input_unit_label.grid(row=row, column=0, sticky="w", pady=5)
        input_unit_entry = ttk.Entry(form, textvariable=input_unit_var)
        input_unit_entry.grid(row=row, column=1, sticky="ew", pady=5)

        row += 1
        hint = ttk.Label(
            form,
            text="",
            foreground="#555555",
            wraplength=480,
            justify=tk.LEFT,
        )
        hint.grid(
            row=row,
            column=0,
            columnspan=2,
            sticky="w",
            pady=(12, 4),
        )

        form.columnconfigure(1, weight=1)

        ttk.Label(
            signal_panel,
            text="Available tags",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")
        signal_list = tk.Listbox(
            signal_panel,
            width=34,
            height=26,
            exportselection=False,
        )
        signal_list.pack(fill=tk.BOTH, expand=True, pady=(5, 0))
        for signal_name in self._available_signal_names():
            signal_list.insert(tk.END, signal_name)

        def insert_selected_signal() -> None:
            selection = signal_list.curselection()
            if not selection:
                return
            signal_name = signal_list.get(selection[0])
            if selected_kind() == BlockKind.FLAG:
                # FLAGs read the chosen tag as their source. Previously this
                # wrote into the disabled semantic-input field, making the
                # list appear unusable.
                parameter_var.set(signal_name)
                return
            current = inputs_var.get().strip()
            inputs_var.set(
                f"{current}, {signal_name}" if current else signal_name
            )

        signal_list.bind(
            "<Double-Button-1>",
            lambda _event: insert_selected_signal(),
        )

        def selected_kind() -> BlockKind:
            return self.model.BLOCK_LIBRARY[kind_var.get()]

        def update_visibility(*_args: Any) -> None:
            kind = selected_kind()
            is_input = kind == BlockKind.INPUT
            is_reference = kind == BlockKind.FLAG

            state_inputs = "disabled" if kind in {
                BlockKind.INPUT,
                BlockKind.FLAG,
            } else "normal"
            inputs_entry.configure(state=state_inputs)

            output_state = "normal"
            if is_reference:
                output_state = "disabled"
            output_entry.configure(state=output_state)

            parameter_entry.configure(
                state=(
                    "normal"
                    if kind in {
                        BlockKind.FLAG,
                        BlockKind.GT,
                        BlockKind.LT,
                        BlockKind.TON,
                        BlockKind.DIV,
                    }
                    else "disabled"
                )
            )

            for widget in (
                input_type_combo,
                input_default_entry,
                input_unit_entry,
            ):
                widget.configure(
                    state=(
                        "readonly"
                        if widget is input_type_combo and is_input
                        else "normal"
                        if is_input
                        else "disabled"
                    )
                )

            if not editing:
                title_var.set(self.model.default_title(kind))

            hints = {
                BlockKind.INPUT: "Output tag is the process tag created or edited by this input block.",
                BlockKind.OUTPUT: "Enter one source tag. Output tag is optional; when present the value is copied to that destination tag.",
                BlockKind.FLAG: "Parameter/source tag is the existing tag that this read-only reference will read.",
                BlockKind.GT: "One input. Parameter is the high comparison setpoint.",
                BlockKind.LT: "One input. Parameter is the low comparison setpoint.",
                BlockKind.TON: "One BOOL input. Parameter is preset time in seconds.",
                BlockKind.DIV: "Use two inputs for A/B, or one input plus a constant divisor parameter.",
                BlockKind.MOVE: "Copy one source tag to a destination tag without changing its data type.",
                BlockKind.AND: "Enter two or more BOOL inputs separated by commas.",
                BlockKind.OR: "Enter two or more BOOL inputs separated by commas.",
            }
            hint.configure(
                text=hints.get(
                    kind,
                    "Enter semantic inputs in calculation order, separated by commas.",
                )
            )

        kind_var.trace_add("write", update_visibility)
        update_visibility()

        buttons = ttk.Frame(form)
        row += 1
        buttons.grid(
            row=row,
            column=0,
            columnspan=2,
            sticky="e",
            pady=(18, 0),
        )

        def apply() -> None:
            snapshot = self._snapshot_state()
            kind = selected_kind()
            inputs = [
                item.strip()
                for item in inputs_var.get().split(",")
                if item.strip()
            ]

            try:
                parameter = self._parameter_for_kind(
                    kind,
                    parameter_var.get(),
                    len(inputs),
                )

                if editing and block:
                    page = self.current_page.get()

                    if block.kind == BlockKind.INPUT:
                        data_type = DataType[input_type_var.get()]
                        default_value = self._parse_value(
                            input_default_var.get(),
                            data_type,
                        )
                        default_value = validate_signal_value(output_var.get().strip(), default_value)
                        updated = self.model.update_input_block(
                            page=page,
                            block_id=block.block_id,
                            tag_name=output_var.get(),
                            data_type=data_type,
                            default_value=default_value,
                            unit=input_unit_var.get().strip(),
                            title=title_var.get(),
                        )

                    elif block.kind == BlockKind.FLAG:
                        updated = self.model.update_FLAG_block(
                            page=page,
                            block_id=block.block_id,
                            source_tag=parameter_var.get(),
                        )

                    else:
                        updated = self.model.update_block_logic(
                            page=page,
                            block_id=block.block_id,
                            inputs=inputs,
                            output_signal=output_var.get(),
                            parameter=parameter,
                            title=title_var.get(),
                        )

                else:
                    x, y = self._viewport_center_model()
                    data_type = DataType[input_type_var.get()]
                    default_value = self._parse_value(
                        input_default_var.get(),
                        data_type,
                    )
                    default_value = validate_signal_value(output_var.get().strip(), default_value)
                    updated = self.model.add_user_block(
                        page=self.current_page.get(),
                        kind=kind,
                        x=x,
                        y=y,
                        input_signals=inputs,
                        output_signal=output_var.get(),
                        title=title_var.get(),
                        parameter=parameter,
                        input_data_type=data_type,
                        input_default=default_value,
                        input_unit=input_unit_var.get().strip(),
                    )

            except (ValueError, KeyError) as exc:
                messagebox.showerror(
                    "Logic Block",
                    str(exc),
                    parent=dialog,
                )
                return

            self.selected_block = updated
            self.selected_blocks = [updated]
            self.selected_wire_id = None
            self._push_undo_snapshot(snapshot)
            self._draw_page()
            self.dirty = True
            dialog.destroy()

        ttk.Button(buttons, text="Apply", command=apply).pack(
            side=tk.LEFT,
            padx=4,
        )
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.LEFT,
            padx=4,
        )

        dialog.wait_window()

    def _sync_control_mode_from_signals(self) -> None:
        bypass = bool(
            self.model.signals.get("LOGIC_BYPASS")
            and self.model.signals["LOGIC_BYPASS"].value
        )
        smart = bool(
            self.model.signals.get("SMART_MODE")
            and self.model.signals["SMART_MODE"].value
        )

        if bypass or not smart:
            self.control_mode.set("BYPASS")
        else:
            self.control_mode.set("SMART")

    def _apply_control_mode(self) -> None:
        smart_selected = self.control_mode.get() == "SMART"

        self.model.ensure_signal(
            "SMART_MODE",
            DataType.BOOL,
            True,
        ).value = smart_selected
        self.model.ensure_signal(
            "LOGIC_BYPASS",
            DataType.BOOL,
            False,
        ).value = not smart_selected

        self.model.execute_scan(0.01)
        self._refresh()
        self.dirty = True

    def capture_filter_baseline(self) -> None:
        """
        Momentary FILTER_RESET pulse:
        - captures current DELTA_T and FAN_POWER as new baselines;
        - resets the latched clean-filter alarm.
        """
        reset_signal = self.model.ensure_signal(
            "FILTER_RESET",
            DataType.BOOL,
            False,
        )

        reset_signal.value = True
        self.model.execute_scan(0.01)
        capture_allowed = bool(
            self.model.signals.get("FILTER_CAPTURE_ALLOWED")
            and self.model.signals["FILTER_CAPTURE_ALLOWED"].value
        )
        reset_signal.value = False
        self.model.execute_scan(0.01)

        if not capture_allowed:
            messagebox.showwarning(
                "Filter Baseline Not Captured",
                "Run the compressor with the fan at HIGH and wait for "
                "Delta-T to reach at least 3 C, then capture again. "
                "The existing alarm and baseline were not cleared.",
                parent=self,
            )

        self._refresh()
        self.dirty = True

    def _refresh_control_status(self) -> None:
        if not hasattr(self, "water_status_label"):
            return

        water_trip = bool(
            self.model.signals.get("WATER_TRIP")
            and self.model.signals["WATER_TRIP"].value
        )
        smart_active = bool(
            self.model.signals.get("SMART_CONTROL_ACTIVE")
            and self.model.signals["SMART_CONTROL_ACTIVE"].value
        )
        hvac_enable = bool(
            self.model.signals.get("HVAC_ENABLE_CMD")
            and self.model.signals["HVAC_ENABLE_CMD"].value
        )

        self.water_status_label.configure(
            text=(
                "WATER TRIP - AC OFF"
                if water_trip
                else "Water level normal"
            ),
            foreground=("#b00020" if water_trip else "#2e7d32"),
        )

        self.smart_status_label.configure(
            text=(
                "Smart features active"
                if smart_active
                else (
                    "Logic bypass active"
                    if self.control_mode.get() == "BYPASS"
                    else "Smart features inactive"
                )
            ),
            foreground=("#1565c0" if smart_active else "#6d4c41"),
        )

        self.enable_status_label.configure(
            text=f"HVAC command: {'ON' if hvac_enable else 'OFF'}",
            foreground=("#2e7d32" if hvac_enable else "#b00020"),
        )

        baseline_delta_t = self.model.signals.get("BASELINE_DELTA_T")
        baseline_fan = self.model.signals.get("BASELINE_FAN_POWER")
        self.filter_status_label.configure(
            text=(
                f"Filter baseline: ΔT="
                f"{float(baseline_delta_t.value):.2f}°C, "
                f"Fan={float(baseline_fan.value):.1f}W"
                if baseline_delta_t is not None and baseline_fan is not None
                else "Filter baseline not available"
            )
        )

    def _create_menu(self) -> None:
        """Desktop-style menus keep secondary commands off the toolbar."""
        menu_bar = tk.Menu(self)

        file_menu = tk.Menu(menu_bar, tearoff=False)
        file_menu.add_command(
            label="Open Project...", accelerator="Ctrl+O",
            command=self.load_layout,
        )
        file_menu.add_command(
            label="Save Project", accelerator="Ctrl+S",
            command=lambda: self.save_layout(show_message=True),
        )
        file_menu.add_command(
            label="Save Project As...", accelerator="Ctrl+Shift+S",
            command=self.save_layout_as,
        )
        file_menu.add_separator()
        file_menu.add_command(
            label="Export Recorded Readings...",
            command=self.export_readings,
        )
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._on_close)
        menu_bar.add_cascade(label="File", menu=file_menu)

        edit_menu = tk.Menu(menu_bar, tearoff=False)
        edit_menu.add_command(
            label="Undo", accelerator="Ctrl+Z", command=self.undo_last_edit,
        )
        edit_menu.add_command(
            label="Enter / Exit Edit Mode", accelerator="F2",
            command=self._toggle_edit_mode,
        )
        edit_menu.add_separator()
        edit_menu.add_command(label="Add Block...", command=self.add_block_dialog)
        edit_menu.add_command(label="Edit Selected Block...", command=self.edit_selected_block)
        edit_menu.add_command(label="Delete Selected Block", command=self.delete_selected_block)
        edit_menu.add_command(
            label="Connect Blocks...",
            command=lambda: self.connect_blocks_dialog(self.selected_block),
        )
        edit_menu.add_command(label="Pin / Input Order...", command=self.edit_connections)
        edit_menu.add_command(label="Align Selected Blocks...", command=self.show_alignment_tools)
        edit_menu.add_separator()
        edit_menu.add_command(label="Reset Layout...", command=self.reset_layout)
        menu_bar.add_cascade(label="Edit", menu=edit_menu)

        view_menu = tk.Menu(menu_bar, tearoff=False)
        view_menu.add_command(label="Dashboard", command=self.show_dashboard)
        view_menu.add_command(label="HVAC Simulation", command=self.show_hvac_frontend)
        view_menu.add_command(label="Mobile App", command=self.show_mobile_app)
        view_menu.add_command(label="Alarm / Trip Event History", command=self.show_alarm_history)
        view_menu.add_separator()
        page_menu = tk.Menu(view_menu, tearoff=False)
        for page in self.model.blocks_by_page:
            page_menu.add_command(
                label=page,
                command=lambda selected=page: self._select_page(selected),
            )
        view_menu.add_cascade(label="Logic Page", menu=page_menu)
        zoom_menu = tk.Menu(view_menu, tearoff=False)
        zoom_menu.add_command(label="Zoom In", accelerator="Ctrl++", command=self.zoom_in)
        zoom_menu.add_command(label="Zoom Out", accelerator="Ctrl+-", command=self.zoom_out)
        zoom_menu.add_command(label="Reset to 100%", command=self.zoom_reset)
        view_menu.add_cascade(label="Zoom", menu=zoom_menu)
        menu_bar.add_cascade(label="View", menu=view_menu)

        simulation_menu = tk.Menu(menu_bar, tearoff=False)
        simulation_menu.add_command(label="Run Simulation", accelerator="F5", command=self.start)
        simulation_menu.add_command(label="Pause Simulation", accelerator="F6", command=self.stop)
        simulation_menu.add_command(label="Single Scan", accelerator="F10", command=self.single_scan)
        simulation_menu.add_separator()
        simulation_menu.add_command(label="Start AC", command=self.start_ac)
        simulation_menu.add_command(label="Stop AC", command=self.stop_ac)
        simulation_menu.add_command(label="Smart Control", command=lambda: self._set_control_mode_menu("SMART"))
        simulation_menu.add_command(label="Logic Bypass", command=lambda: self._set_control_mode_menu("BYPASS"))
        simulation_menu.add_separator()
        simulation_menu.add_command(label="Reset Trips / Alarms", command=self.reset_alarms)
        simulation_menu.add_command(label="Capture Filter Baseline", command=self.capture_filter_baseline)
        simulation_menu.add_command(label="Reset Energy", command=self.reset_energy)
        menu_bar.add_cascade(label="Simulation", menu=simulation_menu)

        tools_menu = tk.Menu(menu_bar, tearoff=False)
        tools_menu.add_command(label="Clear Reading History...", command=self.clear_recorded_readings)
        tools_menu.add_command(label="Clear Alarm / Trip History...", command=self.clear_alarm_trip_history)
        tools_menu.add_command(label="Alignment Tools...", command=self.show_alignment_tools)
        menu_bar.add_cascade(label="Tools", menu=tools_menu)

        help_menu = tk.Menu(menu_bar, tearoff=False)
        help_menu.add_command(label="Controls & Shortcuts", command=self._show_controls_help)
        help_menu.add_command(label="About Smart AC", command=self._show_about)
        menu_bar.add_cascade(label="Help", menu=help_menu)

        self.configure(menu=menu_bar)
        self.menu_bar = menu_bar
        self.bind("<Control-o>", lambda _event: self.load_layout())
        self.bind("<Control-s>", lambda _event: self.save_layout(show_message=True))
        self.bind("<Control-Shift-S>", lambda _event: self.save_layout_as())
        self.bind("<F2>", lambda _event: self._toggle_edit_mode())
        self.bind("<F5>", lambda _event: self.start())
        self.bind("<F6>", lambda _event: self.stop())
        self.bind("<F10>", lambda _event: self.single_scan())

    def _select_page(self, page: str) -> None:
        if page in self.model.blocks_by_page:
            self.current_page.set(page)
            self._draw_page()

    def _set_control_mode_menu(self, mode: str) -> None:
        self.control_mode.set(mode)
        self._apply_control_mode()

    def _show_controls_help(self) -> None:
        messagebox.showinfo(
            "Controls & Shortcuts",
            "F5 Run   |   F6 Pause   |   F10 Single Scan   |   F2 Edit Mode\n"
            "Ctrl+O Open   |   Ctrl+S Save   |   Ctrl+Z Undo\n\n"
            "Secondary commands are available from File, Edit, View, "
            "Simulation, and Tools.",
            parent=self,
        )

    def _show_about(self) -> None:
        messagebox.showinfo(
            "About Smart AC",
            "Smart AC\n\n"
            "Functional block logic, realistic split-AC simulation, live HVAC "
            "front end, mobile controller, historian, trends, and event history.",
            parent=self,
        )

    def _create_toolbar(self) -> None:
        # Always-visible simulation controls.
        self.sim_bar = ttk.Frame(self, padding=5)
        self.sim_bar.pack(side=tk.TOP, fill=tk.X)

        ttk.Button(
            self.sim_bar,
            text="▶ RUN",
            command=self.start,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.sim_bar,
            text="■ PAUSE",
            command=self.stop,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Separator(
            self.sim_bar,
            orient=tk.VERTICAL,
        ).pack(side=tk.LEFT, fill=tk.Y, padx=7)
        ttk.Button(
            self.sim_bar,
            text="AC START",
            command=self.start_ac,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.sim_bar,
            text="AC STOP",
            command=self.stop_ac,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.sim_bar,
            text="HVAC VIEW",
            command=self.show_hvac_frontend,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.sim_bar,
            text="MOBILE APP",
            command=self.show_mobile_app,
        ).pack(side=tk.LEFT, padx=3)

        ttk.Separator(
            self.sim_bar,
            orient=tk.VERTICAL,
        ).pack(side=tk.LEFT, fill=tk.Y, padx=8)

        ttk.Label(
            self.sim_bar,
            text="Page:",
        ).pack(side=tk.LEFT, padx=(4, 5))
        page_combo = ttk.Combobox(
            self.sim_bar,
            textvariable=self.current_page,
            values=list(self.model.blocks_by_page),
            state="readonly",
            width=22,
        )
        page_combo.pack(side=tk.LEFT)
        page_combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._draw_page(),
        )

        ttk.Label(
            self.sim_bar,
            text="Simulation speed:",
        ).pack(side=tk.LEFT, padx=(14, 5))
        speed_combo = ttk.Combobox(
            self.sim_bar,
            textvariable=self.speed,
            values=self.speed_choices,
            state="readonly",
            width=5,
        )
        speed_combo.pack(side=tk.LEFT)
        speed_combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._speed_changed(),
        )

        self.speed_description = ttk.Label(self.sim_bar, text="")
        self.speed_description.pack(side=tk.LEFT, padx=(5, 10))
        self._update_speed_description()

        # Subtle program-time clock fixed to the upper-right corner.  Using
        # themed widgets gives it the same background as the toolbar, so it
        # appears transparent instead of sitting inside a heavy panel.
        self.sim_clock_frame = ttk.Frame(self.sim_bar)
        self.sim_clock_frame.pack(side=tk.RIGHT, padx=(9, 4))
        self.sim_clock_time_label = ttk.Label(
            self.sim_clock_frame,
            text="SIM  00:00:00",
            foreground="#8a9397",
            font=("Consolas", 9),
        )
        self.sim_clock_time_label.pack(side=tk.LEFT)
        self.sim_clock_speed_label = ttk.Label(
            self.sim_clock_frame,
            text="10x",
            foreground="#9aa1a4",
            font=("Segoe UI", 8),
        )
        self.sim_clock_speed_label.pack(side=tk.LEFT, padx=(5, 0))
        self._update_sim_clock()

        self.edit_mode_button = ttk.Button(
            self.sim_bar,
            text="ENTER EDIT MODE",
            command=self._toggle_edit_mode,
        )
        self.edit_mode_button.pack(side=tk.RIGHT, padx=6)

        self.mode_status_label = ttk.Label(
            self.sim_bar,
            text="SIMULATION MODE",
            foreground="#2e7d32",
            font=("Segoe UI", 9, "bold"),
        )
        self.mode_status_label.pack(side=tk.RIGHT, padx=6)

        # Hidden in normal operation. It is packed only in EDIT MODE.
        self.edit_bar = ttk.Frame(self, padding=(6, 0, 6, 6))

        self.undo_button = ttk.Button(
            self.edit_bar,
            text="UNDO",
            command=self.undo_last_edit,
            state=tk.DISABLED,
        )
        self.undo_button.pack(side=tk.LEFT, padx=3)

        ttk.Separator(
            self.edit_bar,
            orient=tk.VERTICAL,
        ).pack(side=tk.LEFT, fill=tk.Y, padx=8)

        ttk.Button(
            self.edit_bar,
            text="ADD BLOCK",
            command=self.add_block_dialog,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.edit_bar,
            text="EDIT BLOCK",
            command=self.edit_selected_block,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.edit_bar,
            text="DELETE BLOCK",
            command=self.delete_selected_block,
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.edit_bar,
            text="CONNECT BLOCKS",
            command=lambda: self.connect_blocks_dialog(self.selected_block),
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            self.edit_bar,
            text="ALIGN BLOCKS",
            command=self.show_alignment_tools,
        ).pack(side=tk.LEFT, padx=3)

        ttk.Label(
            self.edit_bar,
            text=(
                "Drag empty canvas: box-select | Drag selection: move group | "
                "Double-click wire: add route point"
            ),
            foreground="#555555",
        ).pack(side=tk.RIGHT, padx=10)

        # Smart/bypass and process simulation controls remain visible in both
        # modes because they are part of operating the simulator.
        self.control_bar = ttk.Frame(self, padding=(6, 0, 6, 6))

        ttk.Label(
            self.control_bar,
            text="AC control:",
            font=("Segoe UI", 10, "bold"),
        ).pack(side=tk.LEFT, padx=(2, 6))

        ttk.Radiobutton(
            self.control_bar,
            text="SMART MODE",
            variable=self.control_mode,
            value="SMART",
            command=self._apply_control_mode,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Radiobutton(
            self.control_bar,
            text="LOGIC BYPASS",
            variable=self.control_mode,
            value="BYPASS",
            command=self._apply_control_mode,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Separator(
            self.control_bar,
            orient=tk.VERTICAL,
        ).pack(side=tk.LEFT, fill=tk.Y, padx=10)

        self.smart_status_label = ttk.Label(self.control_bar, text="")
        self.smart_status_label.pack(side=tk.LEFT, padx=(4, 6))

        self.enable_status_label = ttk.Label(self.control_bar, text="")
        self.enable_status_label.pack(side=tk.LEFT, padx=6)

        self.water_status_label = ttk.Label(self.control_bar, text="")
        self.water_status_label.pack(side=tk.LEFT, padx=6)

        self.filter_status_label = ttk.Label(
            self.control_bar,
            text="",
            foreground="#555555",
        )
        self.filter_status_label.pack(side=tk.RIGHT, padx=6)

        self._refresh_control_status()

    def _toggle_edit_mode(self) -> None:
        self._set_edit_mode(not self.edit_mode.get())

    def _set_edit_mode(self, enabled: bool) -> None:
        self.edit_mode.set(bool(enabled))

        self.drag_block = None
        self.drag_wire_point = None
        self.resize_block = None
        self.selected_block = None
        self.selected_blocks = []
        self.selected_wire_id = None
        self.marquee_start = None
        self.marquee_current = None
        self.marquee_initial_selection = []
        self.snap_guides = []

        if self.edit_mode.get():
            self.edit_bar.pack(
                side=tk.TOP,
                fill=tk.X,
            )
            self.edit_mode_button.configure(text="EXIT EDIT MODE")
            self.mode_status_label.configure(
                text="EDIT MODE",
                foreground="#b26a00",
            )
            self.status.configure(
                text="EDIT MODE - logic and layout editing enabled"
            )
        else:
            self.edit_bar.pack_forget()
            self.edit_mode_button.configure(text="ENTER EDIT MODE")
            self.mode_status_label.configure(
                text="SIMULATION MODE",
                foreground="#2e7d32",
            )
            self.status.configure(
                text=(
                    f"RUNNING - speed {float(self.speed.get()):g}x"
                    if self.running
                    else "STOPPED"
                )
            )

        self._draw_page()

    def _update_speed_description(self) -> None:
        speed = float(self.speed.get())
        simulated_per_scan = (self.scan_ms / 1000.0) * speed
        self.speed_description.configure(
            text=f"1s → {speed:g}s  |  {simulated_per_scan:g}s/scan"
        )
        if hasattr(self, "sim_clock_time_label"):
            self._update_sim_clock()

    @staticmethod
    def _format_program_clock(total_simulated_s: float) -> str:
        """Format cumulative program time without wrapping after 24 hours."""
        total_seconds = max(0, int(float(total_simulated_s)))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    def _update_sim_clock(self) -> None:
        """Refresh program time, selected speed and run/stop color."""
        if not hasattr(self, "sim_clock_time_label"):
            return
        self.sim_clock_time_label.configure(
            text=f"SIM  {self._format_program_clock(self.simulated_elapsed_s)}",
            foreground="#688874" if self.running else "#8a9397",
        )
        self.sim_clock_speed_label.configure(
            text=f"{float(self.speed.get()):g}x",
            foreground="#77917f" if self.running else "#9aa1a4",
        )

    def _speed_changed(self) -> None:
        self._update_speed_description()
        if self.running:
            self.status.configure(
                text=f"RUNNING - speed {float(self.speed.get()):g}x"
            )
        self.dirty = True

    @property
    def zoom_factor(self) -> float:
        return max(0.25, float(self.zoom_percent.get()) / 100.0)

    def _zoom_changed(self) -> None:
        self._draw_page()
        self.dirty = True

    def zoom_in(self) -> None:
        current = int(self.zoom_percent.get())
        larger = [value for value in self.zoom_choices if value > current]
        if larger:
            self.zoom_percent.set(min(larger))
            self._zoom_changed()

    def zoom_out(self) -> None:
        current = int(self.zoom_percent.get())
        smaller = [value for value in self.zoom_choices if value < current]
        if smaller:
            self.zoom_percent.set(max(smaller))
            self._zoom_changed()

    def zoom_reset(self) -> None:
        self.zoom_percent.set(100)
        self._zoom_changed()

    def _arrow_nudge(self, event: tk.Event, dx: int, dy: int) -> str | None:
        if not self.edit_mode.get() or not self.selected_blocks:
            return None
        widget = event.widget
        if isinstance(widget, (tk.Entry, tk.Text, tk.Listbox, ttk.Entry, ttk.Combobox)):
            return None
        step = 10 if bool(event.state & 0x0001) else 1
        snapshot = self._snapshot_state()
        for block in self.selected_blocks:
            block.x = max(0, block.x + dx * step)
            block.y = max(45, block.y + dy * step)
        self._push_undo_snapshot(snapshot)
        self.dirty = True
        self._draw_page()
        self.status.configure(text=f"Moved {len(self.selected_blocks)} block(s) by {step} px")
        return "break"

    def _align_selected(self, mode: str) -> None:
        blocks = list(self.selected_blocks)
        if len(blocks) < 2:
            return
        snapshot = self._snapshot_state()
        if mode == "left":
            target = min(block.x for block in blocks)
            for block in blocks: block.x = target
        elif mode == "right":
            target = max(block.x + block.w for block in blocks)
            for block in blocks: block.x = target - block.w
        elif mode == "top":
            target = min(block.y for block in blocks)
            for block in blocks: block.y = target
        elif mode == "bottom":
            target = max(block.y + block.h for block in blocks)
            for block in blocks: block.y = target - block.h
        elif mode == "hcenter":
            target = sum(block.x + block.w / 2 for block in blocks) / len(blocks)
            for block in blocks: block.x = int(round(target - block.w / 2))
        elif mode == "vcenter":
            target = sum(block.y + block.h / 2 for block in blocks) / len(blocks)
            for block in blocks: block.y = int(round(target - block.h / 2))
        elif mode == "distribute_h" and len(blocks) >= 3:
            ordered = sorted(blocks, key=lambda block: block.x + block.w / 2)
            first = ordered[0].x + ordered[0].w / 2
            last = ordered[-1].x + ordered[-1].w / 2
            for index, block in enumerate(ordered[1:-1], 1):
                center = first + (last - first) * index / (len(ordered) - 1)
                block.x = int(round(center - block.w / 2))
        elif mode == "distribute_v" and len(blocks) >= 3:
            ordered = sorted(blocks, key=lambda block: block.y + block.h / 2)
            first = ordered[0].y + ordered[0].h / 2
            last = ordered[-1].y + ordered[-1].h / 2
            for index, block in enumerate(ordered[1:-1], 1):
                center = first + (last - first) * index / (len(ordered) - 1)
                block.y = int(round(center - block.h / 2))
        else:
            return
        self._push_undo_snapshot(snapshot)
        self.dirty = True
        self._draw_page()

    def show_alignment_tools(self) -> None:
        if len(self.selected_blocks) < 2:
            messagebox.showinfo("Align Blocks", "Select two or more blocks first.", parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title("Align Selected Blocks")
        dialog.transient(self)
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        actions = (
            ("Align Left", "left"), ("Align Right", "right"),
            ("Align Top", "top"), ("Align Bottom", "bottom"),
            ("Horizontal Centers", "hcenter"), ("Vertical Centers", "vcenter"),
            ("Distribute Horizontally", "distribute_h"),
            ("Distribute Vertically", "distribute_v"),
        )
        for index, (label, mode) in enumerate(actions):
            ttk.Button(frame, text=label, command=lambda value=mode: self._align_selected(value)).grid(
                row=index // 2, column=index % 2, sticky="ew", padx=4, pady=4,
            )
        ttk.Button(frame, text="Close", command=dialog.destroy).grid(
            row=4, column=0, columnspan=2, sticky="e", padx=4, pady=(10, 2),
        )

    def _event_model_xy(self, event: tk.Event) -> tuple[float, float]:
        """Convert scaled canvas coordinates back to model coordinates."""
        factor = self.zoom_factor
        return (
            float(self.canvas.canvasx(event.x)) / factor,
            float(self.canvas.canvasy(event.y)) / factor,
        )

    def _create_body(self) -> None:
        body = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(body, width=260)
        right = ttk.Frame(body)
        body.add(left, weight=0)
        body.add(right, weight=1)

        ttk.Label(left, text="Live Signals", font=("Segoe UI", 11, "bold")).pack(
            anchor="w", padx=8, pady=(8, 4)
        )
        ttk.Label(
            left,
            text="Double-click a Command Control item to operate it.",
            foreground="#555555",
            wraplength=240,
        ).pack(anchor="w", padx=8, pady=(0, 4))

        self.signal_tree = ttk.Treeview(
            left,
            columns=("address", "value", "unit"),
            show="tree headings",
            height=30,
        )
        self.signal_tree.heading("#0", text="Signal")
        self.signal_tree.heading("address", text="Address")
        self.signal_tree.heading("value", text="Value")
        self.signal_tree.heading("unit", text="Unit")
        self.signal_tree.column("#0", width=170)
        self.signal_tree.column("address", width=72, anchor="center")
        self.signal_tree.column("value", width=85, anchor="center")
        self.signal_tree.column("unit", width=55, anchor="center")
        self.signal_tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.signal_tree.bind("<Double-Button-1>", self._signal_tree_double_click)

        self.canvas = tk.Canvas(
            right,
            bg=self.BG,
            highlightthickness=0,
            scrollregion=(0, 0, 3200, 3200),
        )
        xscroll = ttk.Scrollbar(right, orient=tk.HORIZONTAL, command=self.canvas.xview)
        yscroll = ttk.Scrollbar(right, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=xscroll.set, yscrollcommand=yscroll.set)

        self.canvas.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)

        self.canvas.bind("<Double-Button-1>", self._canvas_double_click)
        self.canvas.bind("<Button-1>", self._canvas_click)
        self.canvas.bind("<Button-3>", self._canvas_right_click)
        self.canvas.bind("<B1-Motion>", self._canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._canvas_release)
        self.canvas.bind("<MouseWheel>", self._mousewheel_vertical)
        self.canvas.bind("<Shift-MouseWheel>", self._mousewheel_horizontal)
        self.canvas.bind("<Control-MouseWheel>", self._mousewheel_zoom)
        self.canvas.bind("<Button-4>", self._mousewheel_linux_up)
        self.canvas.bind("<Button-5>", self._mousewheel_linux_down)

        self.drag_block: Optional[FBDBlock] = None
        self.drag_offset = (0, 0)

    def _mousewheel_zoom(self, event: tk.Event) -> None:
        if event.delta > 0:
            self.zoom_in()
        else:
            self.zoom_out()

    def _mousewheel_vertical(self, event: tk.Event) -> None:
        direction = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(direction * 3, "units")

    def _mousewheel_horizontal(self, event: tk.Event) -> None:
        direction = -1 if event.delta > 0 else 1
        self.canvas.xview_scroll(direction * 3, "units")

    def _mousewheel_linux_up(self, _event: tk.Event) -> None:
        self.canvas.yview_scroll(-3, "units")

    def _mousewheel_linux_down(self, _event: tk.Event) -> None:
        self.canvas.yview_scroll(3, "units")

    def _update_canvas_scrollregion(self) -> None:
        blocks = self.model.blocks_by_page[self.current_page.get()]
        max_x = max(
            (block.x + block.w for block in blocks),
            default=1500,
        )
        max_y = max(
            (block.y + block.h for block in blocks),
            default=900,
        )
        factor = self.zoom_factor
        self.canvas.configure(
            scrollregion=(
                0,
                0,
                max(900, (max_x + 500) * factor),
                max(800, (max_y + 700) * factor),
            )
        )

    def _create_statusbar(self) -> None:
        self.status = ttk.Label(
            self,
            text="STOPPED",
            relief=tk.SUNKEN,
            anchor="w",
            padding=4,
        )
        self.status.pack(side=tk.BOTTOM, fill=tk.X)

    def start(self) -> None:
        # Capture the initial program-time row before the first simulation
        # scan. Subsequent rows are scheduled from this program-time boundary.
        self._capture_monitoring()
        self.running = True
        self.status.configure(
            text=f"RUNNING - speed {float(self.speed.get()):g}x"
        )
        self._refresh()

    def stop(self) -> None:
        self.running = False
        self.status.configure(text="STOPPED")
        self._refresh()

    def reset_alarms(self) -> None:
        self.model.ensure_signal("ALARM_RESET", DataType.BOOL, False).value = True
        self.model.ensure_signal("SAFETY_RESET", DataType.BOOL, False).value = True
        self.model.execute_scan(1.0)
        self.model.signals["ALARM_RESET"].value = False
        self.model.signals["SAFETY_RESET"].value = False
        self.model.signals["AC_RUN_COMMAND"].value = False
        self.model.execute_scan(0.01)
        self._capture_monitoring()
        self._refresh()

    def reset_energy(self) -> None:
        self.model.energy_kwh = 0.0
        self.model.signals["KWH"].value = 0.0
        self.model.signals["COST"].value = 0.0
        self._refresh()

    def toggle_ac_run_command(self) -> None:
        if bool(self.model.signals["AC_RUN_COMMAND"].value):
            self.stop_ac()
        else:
            self.start_ac()

    def start_ac(self) -> None:
        permissive = bool(
            self.model.signals.get("PERMISSIVE_TO_START")
            and self.model.signals["PERMISSIVE_TO_START"].value
        )
        trip_active = bool(
            self.model.signals.get("SAFETY_TRIP_CONDITION")
            and self.model.signals["SAFETY_TRIP_CONDITION"].value
        )
        if not permissive or trip_active:
            messagebox.showwarning(
                "AC Start Blocked",
                "Clear the trip condition, reset the trip, then press START AC.",
                parent=self,
            )
            return
        self.model.signals["AC_RUN_COMMAND"].value = True
        self.model.execute_scan(0.01)
        self.dirty = True
        self._capture_monitoring()
        self._refresh()

    def stop_ac(self) -> None:
        self.model.signals["AC_RUN_COMMAND"].value = False
        self.model.execute_scan(0.01)
        self.dirty = True
        self._capture_monitoring()
        self._refresh()

    def _event_reading(self, name: str, digits: int = 1) -> str:
        signal = self.model.signals.get(name)
        if signal is None:
            return "--"
        try:
            value = f"{float(signal.value):.{digits}f}"
        except (TypeError, ValueError):
            value = str(signal.value)
        return f"{value} {signal.unit}".strip()

    def _sensor_fault_reason(self, active: bool) -> str:
        ranges = {
            "RETURN_AIR_TEMP": (-20.0, 60.0),
            "SUPPLY_AIR_TEMP": (-30.0, 50.0),
            "SUCTION_PRESSURE": (0.0, 600.0),
            "DISCHARGE_PRESSURE": (0.0, 700.0),
            "SUCTION_TEMP": (-50.0, 100.0),
            "DISCHARGE_TEMP": (-50.0, 160.0),
            "HUMIDITY": (0.0, 100.0),
            "CURRENT": (0.0, 100.0),
            "VOLTAGE": (100.0, 300.0),
        }
        invalid: list[str] = []
        for name, (low, high) in ranges.items():
            signal = self.model.signals.get(name)
            try:
                value = float(signal.value) if signal is not None else float("nan")
            except (TypeError, ValueError):
                value = float("nan")
            if not isfinite(value) or value < low or value > high:
                invalid.append(f"{name}={self._event_reading(name)}")
        if active:
            return (
                "Out-of-range sensor reading(s): " + ", ".join(invalid)
                if invalid else "Sensor plausibility timer elapsed"
            )
        return "All monitored sensor readings returned to valid ranges"

    def _alarm_trip_reason(self, name: str, active: bool) -> str:
        if name == "FATAL_TRIP":
            return (
                "NO_FATAL permissive input became FALSE"
                if active else "NO_FATAL permissive input returned TRUE"
            )
        if name == "WATER_TRIP":
            return (
                "Drain float switch is HIGH; water trip is immediate"
                if active else "Drain float switch returned to NORMAL"
            )
        if name == "LOW_PRESSURE_TRIP":
            state = "fell to" if active else "returned to"
            return (
                f"Suction pressure {state} {self._event_reading('SUCTION_PRESSURE')} "
                f"(low limit {self._event_reading('LOW_PRESSURE_TRIP_LIMIT')})"
            )
        if name == "HIGH_PRESSURE_TRIP":
            state = "rose to" if active else "returned to"
            return (
                f"Discharge pressure {state} {self._event_reading('DISCHARGE_PRESSURE')} "
                f"(high limit {self._event_reading('HIGH_PRESSURE_TRIP_LIMIT')}; "
                "3 s delay)"
            )
        if name == "OVERCURRENT_TRIP":
            state = "rose to" if active else "returned to"
            return (
                f"Current {state} {self._event_reading('CURRENT')} "
                f"(maximum {self._event_reading('MAX_CURRENT_LIMIT')})"
            )
        if name == "HIGH_DISCHARGE_TEMP_TRIP":
            state = "rose to" if active else "returned to"
            return (
                f"Discharge temperature {state} {self._event_reading('DISCHARGE_TEMP')} "
                f"(high limit {self._event_reading('HIGH_DISCHARGE_TEMP_TRIP_LIMIT')}; "
                "10 s delay)"
            )
        if name == "ANTI_FREEZE_TRIP":
            state = "fell to" if active else "returned to"
            return (
                f"Supply-air temperature {state} {self._event_reading('SUPPLY_AIR_TEMP')} "
                f"(freeze limit {self._event_reading('ANTI_FREEZE_TRIP_LIMIT')}; "
                "30 s delay)"
            )
        if name == "SENSOR_FAULT_ALARM":
            return self._sensor_fault_reason(active)
        if name == "LOW_REFRIG_ALARM":
            return (
                f"Refrigerant estimate {self._event_reading('REFRIG_LEVEL_EST_PCT')} "
                f"({self.model.signals['REFRIG_LEVEL_STATUS'].value}); "
                f"superheat {self._event_reading('SUPERHEAT')}"
                if active else
                "Refrigerant inference returned to NORMAL"
            )
        if name == "CLEAN_FILTER_ALARM":
            return (
                "Filter deviation detected: "
                f"fan {self._event_reading('FAN_POWER_CHANGE_PCT')}, "
                f"total power {self._event_reading('TOTAL_POWER_CHANGE_PCT')}, "
                f"Delta-T {self._event_reading('DELTA_T_CHANGE_PCT')}"
                if active else
                "Filter alarm cleared after a valid baseline capture/reset"
            )
        if name == "DOOR_WINDOW_ALARM":
            opened = [
                label for signal_name, label in (
                    ("DOOR_OPEN", "door"), ("WINDOW_OPEN", "window"),
                )
                if bool(
                    self.model.signals.get(signal_name)
                    and self.model.signals[signal_name].value
                )
            ]
            return (
                f"HVAC was running while {' and '.join(opened) or 'door/window'} was open"
                if active else "Door/window HVAC alarm condition cleared"
            )
        if name == "DRAIN_ALARM":
            return (
                "Drain float remained HIGH long enough to raise the alarm"
                if active else "Drain float returned to NORMAL"
            )
        return "Condition became active" if active else "Condition cleared"

    def _capture_monitoring(
        self,
        force_reading: bool = False,
    ) -> None:
        alarm_values = {
            name: bool(
                self.model.signals.get(name)
                and self.model.signals[name].value
            )
            for name in self.ALARM_TRIP_HISTORY_SIGNALS
        }
        self.event_log.capture_alarms(
            alarm_values,
            program_time_s=self.simulated_elapsed_s,
            reasons={
                name: self._alarm_trip_reason(name, active)
                for name, active in alarm_values.items()
            },
            labels={
                name: metadata[0]
                for name, metadata in self.ALARM_TRIP_HISTORY_SIGNALS.items()
            },
            categories={
                name: metadata[1]
                for name, metadata in self.ALARM_TRIP_HISTORY_SIGNALS.items()
            },
        )
        numeric: dict[str, float] = {"SIM_TIME_S": self.simulated_elapsed_s}
        for name in ("ROOM_TEMP", "DELTA_T", "KW", "KWH", "SUPERHEAT"):
            try:
                numeric[name] = float(self.model.signals[name].value)
            except (KeyError, TypeError, ValueError):
                continue
        self.event_log.capture_trend(numeric)
        simulated_now = max(0.0, float(self.simulated_elapsed_s))
        interval = max(0.001, float(self.reading_interval_sim_s))

        # Compatibility with app objects restored from an older session and
        # with lightweight test instances created without __init__.
        next_sample = getattr(self, "next_reading_simulated_s", None)
        if next_sample is None:
            if self.last_reading_simulated_s is None:
                next_sample = 0.0
            else:
                next_sample = float(self.last_reading_simulated_s) + interval

        if force_reading:
            self._append_program_time_reading(simulated_now)
            self.last_reading_simulated_s = simulated_now
            self.next_reading_simulated_s = simulated_now + interval
            return

        # Use fixed program-time boundaries rather than elapsed wall-clock
        # time. The loop also preserves every due interval if a large/fast
        # simulation scan crosses more than one five-minute boundary.
        while simulated_now + 1e-9 >= float(next_sample):
            self._append_program_time_reading(float(next_sample))
            self.last_reading_simulated_s = float(next_sample)
            next_sample = float(next_sample) + interval
        self.next_reading_simulated_s = float(next_sample)

    def _append_program_time_reading(self, sample_simulated_s: float) -> None:
        """Store one historian row labelled only by program simulation time."""
        readings: dict[str, object] = {
            "PROGRAM_TIME": self._format_program_clock(sample_simulated_s),
            "PROGRAM_TIME_S": float(sample_simulated_s),
        }
        for signal in sorted(self.model.signals.values(), key=lambda item: item.address):
            if signal.name.startswith(("REF_", "_")):
                continue
            readings[signal.name] = signal.value
        self.event_log.capture_readings(readings)

    def export_readings(self) -> None:
        if not self.event_log.readings:
            self._capture_monitoring(force_reading=True)
        selected = filedialog.asksaveasfilename(
            title="Export Recorded Readings",
            defaultextension=".xlsx",
            filetypes=(("Excel Workbook", "*.xlsx"),),
            initialdir=str(self.exports_dir),
            initialfile="smart_ac_readings.xlsx",
            parent=self,
        )
        if not selected:
            return
        metadata = [
            {
                "address": int(signal.address),
                "name": signal.name,
                "data_type": signal.data_type.value,
                "unit": signal.unit,
            }
            for signal in self.model.signals.values()
            if not signal.name.startswith(("REF_", "_"))
        ]
        try:
            export_readings_xlsx(Path(selected), self.event_log.readings, metadata)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Export Readings", f"Could not export readings:\n{exc}", parent=self)
            return
        self.event_log.add(f"Readings exported: {Path(selected).name}")
        messagebox.showinfo(
            "Export Readings",
            f"Exported {len(self.event_log.readings):,} recorded samples to:\n{selected}",
            parent=self,
        )

    def clear_recorded_readings(self) -> None:
        if messagebox.askyesno(
            "Clear Recorded Readings",
            "Clear all readings and trend history from memory?",
            parent=self,
        ):
            self.event_log.clear_readings()
            self.last_reading_simulated_s = None
            self.next_reading_simulated_s = max(
                0.0, float(self.simulated_elapsed_s)
            )
            self._capture_monitoring()

    def single_scan(self) -> None:
        sim_dt = (self.scan_ms / 1000.0) * self.speed.get()
        self.model.execute_scan(sim_dt)
        self.simulated_elapsed_s += sim_dt
        self._capture_monitoring()
        self._refresh()
        self.status.configure(text=f"SINGLE SCAN - {sim_dt:g} simulated seconds")

    def _mode_reason(self) -> str:
        mode = str(self.model.signals["ACTIVE_MODE"].value)
        reasons = {
            "SAFETY_OFF": "A safety trip condition is active",
            "WATER_LEVEL_TRIP": "Drain level safety trip",
            "LOGIC_BYPASS": "Smart control bypassed",
            "MAINTAIN_MIN_COOLING": "Door/window open or room empty",
            "DRY_MODE": "High humidity",
            "PRE_COOLING": "User approaching the zone",
            "NORMAL_OPERATION": "Home/presence detected",
            "IDLE": (
                "Trip cleared; operator reset required"
                if bool(self.model.signals.get("RESTART_REQUIRED") and self.model.signals["RESTART_REQUIRED"].value)
                else "No occupancy demand"
            ),
        }
        return reasons.get(mode, "No reason available")

    def _create_alarm_history_tree(self, parent: tk.Misc) -> ttk.Treeview:
        columns = (
            "program_time", "recorded_at", "event_type",
            "state", "event", "reason",
        )
        container = ttk.Frame(parent)
        container.pack(fill=tk.BOTH, expand=True)
        tree = ttk.Treeview(
            container,
            columns=columns,
            show="headings",
            height=18,
        )
        headings = {
            "program_time": "PROGRAM TIME",
            "recorded_at": "RECORDED AT",
            "event_type": "TYPE",
            "state": "STATE",
            "event": "EVENT",
            "reason": "REASON / TRIGGER",
        }
        widths = {
            "program_time": 105,
            "recorded_at": 150,
            "event_type": 65,
            "state": 75,
            "event": 185,
            "reason": 500,
        }
        for name in columns:
            tree.heading(name, text=headings[name])
            tree.column(
                name,
                width=widths[name],
                minwidth=55,
                anchor="w",
                stretch=(name == "reason"),
            )
        scrollbar = ttk.Scrollbar(
            container, orient=tk.VERTICAL, command=tree.yview,
        )
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        tree.tag_configure("trip_active", foreground="#b00020")
        tree.tag_configure("alarm_active", foreground="#b26a00")
        tree.tag_configure("cleared", foreground="#2e7d32")
        return tree

    def _populate_alarm_history_tree(self, tree: ttk.Treeview) -> None:
        tree.delete(*tree.get_children())
        for event in reversed(self.event_log.alarm_history):
            tag = (
                "cleared" if event.state == "CLEARED"
                else "trip_active" if event.event_type == "TRIP"
                else "alarm_active"
            )
            tree.insert(
                "",
                tk.END,
                values=(
                    event.program_time,
                    event.recorded_at.replace("T", " "),
                    event.event_type,
                    event.state,
                    event.display_name,
                    event.reason,
                ),
                tags=(tag,),
            )

    def show_alarm_history(self) -> None:
        window = self._alarm_history_window
        if window is not None and window.winfo_exists():
            window.lift()
            window.focus_force()
            return
        self._capture_monitoring()
        window = tk.Toplevel(self)
        self._alarm_history_window = window
        window.title("Alarm / Trip Event History - Last 20")
        window.geometry("1220x520")
        window.minsize(900, 380)
        window.iconphoto(True, self._app_icon)
        window.protocol("WM_DELETE_WINDOW", self._close_alarm_history)

        header = ttk.Frame(window, padding=(10, 10, 10, 5))
        header.pack(fill=tk.X)
        ttk.Label(
            header,
            text="LAST 20 ALARM / TRIP EVENTS",
            font=("Segoe UI", 12, "bold"),
        ).pack(side=tk.LEFT)
        ttk.Label(
            header,
            text="Program time is simulation time; newest event is shown first.",
            foreground="#59656b",
        ).pack(side=tk.LEFT, padx=18)
        ttk.Button(
            header,
            text="CLEAR HISTORY",
            command=self.clear_alarm_trip_history,
        ).pack(side=tk.RIGHT)

        body = ttk.Frame(window, padding=(10, 5, 10, 10))
        body.pack(fill=tk.BOTH, expand=True)
        window.history_tree = self._create_alarm_history_tree(body)  # type: ignore[attr-defined]
        self._refresh_alarm_history_window()

    def _close_alarm_history(self) -> None:
        window = self._alarm_history_window
        self._alarm_history_window = None
        if window is not None and window.winfo_exists():
            window.destroy()

    def _refresh_alarm_history_window(self) -> None:
        window = self._alarm_history_window
        if window is None or not window.winfo_exists():
            self._alarm_history_window = None
            return
        self._populate_alarm_history_tree(window.history_tree)  # type: ignore[attr-defined]

    def clear_alarm_trip_history(self) -> None:
        if not messagebox.askyesno(
            "Clear Alarm / Trip History",
            "Permanently clear the stored alarm and trip event history?",
            parent=self._alarm_history_window or self,
        ):
            return
        self.event_log.clear_alarm_history()
        self._refresh_alarm_history_window()
        dashboard = self._dashboard
        if dashboard is not None and dashboard.winfo_exists():
            self._populate_alarm_history_tree(  # type: ignore[attr-defined]
                dashboard.alarm_history_tree,
            )

    def show_dashboard(self) -> None:
        if self._dashboard is not None and self._dashboard.winfo_exists():
            self._dashboard.lift()
            return
        dashboard = tk.Toplevel(self)
        self._capture_monitoring()
        self._dashboard = dashboard
        dashboard.title("Smart AC")
        dashboard.geometry("1050x780")
        dashboard.iconphoto(True, self._app_icon)
        notebook = ttk.Notebook(dashboard)
        notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        summary = ttk.Frame(notebook, padding=16)
        events = ttk.Frame(notebook, padding=8)
        alarm_history = ttk.Frame(notebook, padding=8)
        trend = ttk.Frame(notebook, padding=8)
        boolean_outputs = ttk.Frame(notebook, padding=12)
        notebook.add(summary, text="Summary")
        notebook.add(boolean_outputs, text="Boolean Output LEDs")
        notebook.add(events, text="Events")
        notebook.add(alarm_history, text="Alarm / Trip History (20)")
        notebook.add(trend, text="Trend")

        dashboard.metric_labels = {}  # type: ignore[attr-defined]
        dashboard_controls = ttk.LabelFrame(summary, text="AC Controls", padding=10)
        dashboard_controls.grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(0, 12))
        ttk.Radiobutton(
            dashboard_controls, text="SMART MODE", variable=self.control_mode,
            value="SMART", command=self._apply_control_mode,
        ).pack(side=tk.LEFT, padx=5)
        ttk.Radiobutton(
            dashboard_controls, text="LOGIC BYPASS", variable=self.control_mode,
            value="BYPASS", command=self._apply_control_mode,
        ).pack(side=tk.LEFT, padx=5)
        ttk.Button(
            dashboard_controls, text="RESET TRIPS / ALARMS",
            command=self.reset_alarms,
        ).pack(side=tk.LEFT, padx=10)
        ttk.Button(
            dashboard_controls, text="START AC",
            command=self.start_ac,
        ).pack(side=tk.LEFT, padx=5)
        ttk.Button(
            dashboard_controls, text="STOP AC", command=self.stop_ac,
        ).pack(side=tk.LEFT, padx=5)
        ttk.Button(
            dashboard_controls, text="RESET FILTER / CAPTURE BASELINE",
            command=self.capture_filter_baseline,
        ).pack(side=tk.LEFT, padx=5)

        metrics = (
            "ACTIVE_MODE", "FINAL_SP", "FINAL_FAN", "FINAL_MODE",
            "ROOM_TEMP", "DELTA_T", "SUPERHEAT", "KW", "KWH", "COST",
            "OUTDOOR_TEMP", "CURRENT", "COMPRESSOR_RUNTIME_S",
            "COMPRESSOR_OFFTIME_S", "ACTUAL_FAN_SPEED",
            "BASELINE_DELTA_T", "BASELINE_FAN_POWER",
        )
        for row, name in enumerate(metrics):
            display_row = row + 1
            ttk.Label(summary, text=name, font=("Segoe UI", 10, "bold")).grid(row=display_row, column=0, sticky="w", padx=8, pady=5)
            label = ttk.Label(summary, text="-")
            label.grid(row=display_row, column=1, sticky="w", padx=8, pady=5)
            dashboard.metric_labels[name] = label  # type: ignore[attr-defined]
        dashboard.reason_label = ttk.Label(summary, text="", foreground="#295a8a", wraplength=650)  # type: ignore[attr-defined]
        dashboard.reason_label.grid(row=len(metrics) + 1, column=0, columnspan=2, sticky="w", padx=8, pady=12)  # type: ignore[attr-defined]

        # Every Boolean produced by the logic is represented as a real LED.
        produced_boolean_names = {
            block.output
            for blocks in self.model.blocks_by_page.values()
            for block in blocks
            if block.output
            and block.kind not in {BlockKind.INPUT, BlockKind.FLAG}
            and block.output in self.model.signals
            and self.model.signals[block.output].data_type == DataType.BOOL
            and not block.output.startswith(("_", "REF_"))
        }
        produced_boolean_names.update({
            "HVAC_RUNNING", "COMPRESSOR_RUNNING", "COOLING_DEMAND",
            "COMPRESSOR_LOCKOUT", "HVAC_ENABLE_CMD",
        })
        dashboard.boolean_leds = {}  # type: ignore[attr-defined]
        for index, name in enumerate(sorted(produced_boolean_names)):
            row, column = divmod(index, 4)
            cell = ttk.LabelFrame(boolean_outputs, text=name, padding=(8, 6))
            cell.grid(row=row, column=column, sticky="ew", padx=5, pady=5)
            boolean_outputs.columnconfigure(column, weight=1)
            led = tk.Canvas(cell, width=30, height=30, highlightthickness=0, bg="#f0f0f0")
            led.pack(side=tk.LEFT, padx=(0, 7))
            lamp = led.create_oval(4, 4, 26, 26, fill="#5d1717", outline="#7f0000", width=2)
            state = ttk.Label(cell, text="FALSE", font=("Segoe UI", 9, "bold"))
            state.pack(side=tk.LEFT)
            dashboard.boolean_leds[name] = (led, lamp, state)  # type: ignore[attr-defined]

        dashboard.events_text = tk.Text(events, state=tk.DISABLED, font=("Consolas", 9))  # type: ignore[attr-defined]
        dashboard.events_text.pack(fill=tk.BOTH, expand=True)  # type: ignore[attr-defined]
        dashboard.alarm_history_tree = self._create_alarm_history_tree(alarm_history)  # type: ignore[attr-defined]
        dashboard.trend_canvas = tk.Canvas(trend, bg="white", highlightthickness=1, highlightbackground="#999")  # type: ignore[attr-defined]
        dashboard.trend_canvas.pack(fill=tk.BOTH, expand=True)  # type: ignore[attr-defined]
        controls = ttk.Frame(trend)
        controls.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(controls, text="Trends update while RUN is active; STEP adds one sample.").pack(side=tk.LEFT)
        ttk.Button(controls, text="CLEAR HISTORY", command=self.clear_recorded_readings).pack(side=tk.RIGHT)
        self._refresh_dashboard()

    def show_hvac_frontend(self) -> None:
        """Open the image-based operating front end on the live logic model."""
        if self._hvac_frontend is not None and self._hvac_frontend.winfo_exists():
            self._hvac_frontend.lift()
            self._hvac_frontend.focus_force()
            return
        try:
            from hvac_frontend import HVACFrontend
            self._hvac_frontend = HVACFrontend(self)
        except (FileNotFoundError, OSError, tk.TclError) as exc:
            self._hvac_frontend = None
            messagebox.showerror(
                "HVAC Front End",
                f"Could not open the HVAC front end:\n{exc}",
                parent=self,
            )

    def _open_startup_frontend(self) -> None:
        """Use the HVAC front end as the application's initial visible view."""
        pending = getattr(self, "_startup_frontend_after_id", None)
        if pending is not None:
            try:
                self.after_cancel(pending)
            except tk.TclError:
                pass
            self._startup_frontend_after_id = None
        self.withdraw()
        self.show_hvac_frontend()
        frontend = self._hvac_frontend
        if frontend is None or not frontend.winfo_exists():
            self.deiconify()
            return
        frontend.lift()
        frontend.focus_force()

    def show_logic_editor(self) -> None:
        """Reveal the full FBD editor without stopping the live front end."""
        self.deiconify()
        self.lift()
        self.focus_force()

    def show_mobile_app(self) -> None:
        """Open the phone-sized controller on the same live FBD model."""
        if self._mobile_app is not None and self._mobile_app.winfo_exists():
            self._mobile_app.lift()
            self._mobile_app.focus_force()
            return
        try:
            from mobile_app import SmartACMobileApp
            self._mobile_app = SmartACMobileApp(self)
        except (OSError, tk.TclError, ValueError) as exc:
            self._mobile_app = None
            messagebox.showerror(
                "Mobile App",
                f"Could not open the mobile controller:\n{exc}",
                parent=self,
            )

    def _refresh_dashboard(self) -> None:
        dashboard = self._dashboard
        if dashboard is None or not dashboard.winfo_exists():
            self._dashboard = None
            return
        for name, label in dashboard.metric_labels.items():  # type: ignore[attr-defined]
            signal = self.model.signals.get(name)
            label.configure(text=(f"{self._format_signal(signal)} {signal.unit}" if signal else "-"))
        for name, (led, lamp, state) in dashboard.boolean_leds.items():  # type: ignore[attr-defined]
            signal = self.model.signals.get(name)
            is_on = bool(signal and signal.value)
            led.itemconfigure(
                lamp,
                fill="#35e65c" if is_on else "#5d1717",
                outline="#0b7a25" if is_on else "#7f0000",
            )
            state.configure(
                text="TRUE / ON" if is_on else "FALSE / OFF",
                foreground="#08752a" if is_on else "#a31515",
            )
        dashboard.reason_label.configure(  # type: ignore[attr-defined]
            text=f"Control decision: {self._mode_reason()}"
        )
        box = dashboard.events_text  # type: ignore[attr-defined]
        box.configure(state=tk.NORMAL)
        box.delete("1.0", tk.END)
        box.insert("1.0", "\n".join(f"{e.timestamp} [{e.level}] {e.message}" for e in self.event_log.events))
        box.configure(state=tk.DISABLED)
        self._populate_alarm_history_tree(  # type: ignore[attr-defined]
            dashboard.alarm_history_tree,
        )

        canvas = dashboard.trend_canvas  # type: ignore[attr-defined]
        canvas.delete("all")
        width, height = max(100, canvas.winfo_width()), max(100, canvas.winfo_height())
        canvas.create_line(45, 15, 45, height - 30, fill="#777777")
        canvas.create_line(45, height - 30, width - 15, height - 30, fill="#777777")
        samples = list(self.event_log.trends)
        colors = {"ROOM_TEMP": "#d32f2f", "DELTA_T": "#1976d2", "SUPERHEAT": "#388e3c"}
        for index, (name, color) in enumerate(colors.items()):
            values = [sample[name] for sample in samples if name in sample]
            if len(values) < 2:
                continue
            low, high = min(values), max(values)
            span = high - low
            points = []
            for i, value in enumerate(values):
                x = 45 + i * (width - 65) / max(1, len(values) - 1)
                y = (
                    height / 2
                    if abs(span) < 1e-9
                    else height - 30 - (value - low) * (height - 55) / span
                )
                points.extend((x, y))
            canvas.create_line(*points, fill=color, width=2)
            canvas.create_text(55, 15 + index * 18, text=f"{name}: {values[-1]:.2f}", fill=color, anchor="w")
            canvas.create_oval(points[-2]-3, points[-1]-3, points[-2]+3, points[-1]+3, fill=color, outline=color)
        dashboard.after(500, self._refresh_dashboard)

    def _loop(self) -> None:
        if self.running:
            sim_dt = (self.scan_ms / 1000.0) * self.speed.get()
            self.model.execute_scan(sim_dt)
            self.simulated_elapsed_s += sim_dt
            self._capture_monitoring()
            self._refresh()
        self.after(self.scan_ms, self._loop)

    def _draw_grid(self) -> None:
        for x in range(0, 3200, 20):
            self.canvas.create_line(x, 0, x, 3200, fill=self.GRID)
        for y in range(0, 3200, 20):
            self.canvas.create_line(0, y, 3200, y, fill=self.GRID)

    def _draw_page(self) -> None:
        self.canvas.delete("all")
        self.connection_geometry = {}
        self._draw_grid()

        page = self.current_page.get()
        self.canvas.create_text(
            20, 20,
            text=f"PROGRAM: SMART AC    PAGE: {page.upper()}",
            anchor="nw",
            font=("Consolas", 15, "bold"),
            fill=self.HEADER
        )

        self._draw_auto_wires(page)

        for block in self.model.blocks_by_page[page]:
            self._draw_block(block)

        self._draw_selection_overlays()

        if abs(self.zoom_factor - 1.0) > 1e-9:
            self.canvas.scale(
                "all",
                0,
                0,
                self.zoom_factor,
                self.zoom_factor,
            )

        self._update_canvas_scrollregion()
        self._refresh()

    def _producer_center(
        self,
        page: str,
        signal_name: str,
    ) -> Optional[tuple[float, float]]:
        for block in self.model.blocks_by_page[page]:
            if block.output == signal_name:
                return (
                    float(block.x + block.w),
                    float(block.y + block.h / 2),
                )
        return None

    @staticmethod
    def _input_terminal_y(block: FBDBlock, index: int) -> float:
        """Evenly distribute all input terminals inside the block height."""
        count = max(1, len(block.inputs))
        usable_top = block.y + 24
        usable_bottom = block.y + block.h - 12
        if count == 1:
            return (usable_top + usable_bottom) / 2
        step = (usable_bottom - usable_top) / (count - 1)
        return usable_top + index * step

    @staticmethod
    def _connection_id(
        page: str,
        block: FBDBlock,
        signal_name: str,
        input_index: int,
    ) -> str:
        """
        Create a stable connection ID.

        Signal occurrence is used instead of terminal index so reordering
        the block inputs does not lose the saved wire route.
        """
        visual_inputs = (
            block.display_inputs
            if block.display_inputs
            else block.inputs
        )
        occurrence = sum(
            1
            for existing in visual_inputs[: input_index + 1]
            if existing == signal_name
        ) - 1
        return f"{page}|{block.block_id}|{signal_name}|{occurrence}"

    @staticmethod
    def _snap(value: float, grid: int = 10) -> float:
        return float(round(value / grid) * grid)

    @classmethod
    def _magnet_coordinate(
        cls,
        value: float,
        anchors: list[float],
        threshold: float = 12.0,
    ) -> float:
        nearby = [anchor for anchor in anchors if abs(anchor - value) <= threshold]
        if nearby:
            return min(nearby, key=lambda anchor: abs(anchor - value))
        return cls._snap(value)

    def _magnetic_wire_point(
        self,
        connection_id: str,
        index: int,
        x: float,
        y: float,
    ) -> tuple[float, float]:
        geometry = self.connection_geometry.get(connection_id, {})
        waypoints = self._ensure_manual_route(connection_id)
        reference_points = [
            geometry.get("source"), geometry.get("destination"),
            *[point for point_index, point in enumerate(waypoints) if point_index != index],
        ]
        valid_points = [
            point for point in reference_points
            if isinstance(point, tuple) and len(point) == 2
        ]
        x_anchors = [float(point[0]) for point in valid_points]
        y_anchors = [float(point[1]) for point in valid_points]
        snapped_x = self._magnet_coordinate(x, x_anchors)
        snapped_y = self._magnet_coordinate(y, y_anchors)
        self.snap_guides = []
        if any(abs(snapped_x - anchor) < 1e-9 for anchor in x_anchors):
            self.snap_guides.append(("v", snapped_x))
        if any(abs(snapped_y - anchor) < 1e-9 for anchor in y_anchors):
            self.snap_guides.append(("h", snapped_y))
        return snapped_x, snapped_y

    def _magnetic_group_delta(self, dx: int, dy: int) -> tuple[int, int]:
        primary = self.drag_block
        if primary is None or primary.block_id not in self.drag_group_origins:
            return dx, dy
        origin_x, origin_y = self.drag_group_origins[primary.block_id]
        proposed_x = origin_x + dx
        proposed_y = origin_y + dy
        others = [
            block for block in self.model.blocks_by_page[self.current_page.get()]
            if block not in self.selected_blocks
        ]
        x_anchors: list[float] = []
        y_anchors: list[float] = []
        for block in others:
            x_anchors.extend((block.x, block.x + block.w / 2, block.x + block.w))
            y_anchors.extend((block.y, block.y + block.h / 2, block.y + block.h))
            y_anchors.extend(
                self._input_terminal_y(block, index)
                for index in range(len(self.model.visual_inputs(block)))
            )

        moving_x = (proposed_x, proposed_x + primary.w / 2, proposed_x + primary.w)
        moving_y = (proposed_y, proposed_y + primary.h / 2, proposed_y + primary.h)
        close_x = [
            (anchor - moving, anchor)
            for anchor in x_anchors for moving in moving_x
            if abs(anchor - moving) <= 10
        ]
        close_y = [
            (anchor - moving, anchor)
            for anchor in y_anchors for moving in moving_y
            if abs(anchor - moving) <= 10
        ]
        self.snap_guides = []
        if close_x:
            correction, anchor = min(close_x, key=lambda match: abs(match[0]))
            dx += int(round(correction))
            self.snap_guides.append(("v", anchor))
        else:
            dx += int(round(self._snap(proposed_x) - proposed_x))
        if close_y:
            correction, anchor = min(close_y, key=lambda match: abs(match[0]))
            dy += int(round(correction))
            self.snap_guides.append(("h", anchor))
        else:
            dy += int(round(self._snap(proposed_y) - proposed_y))
        return dx, dy

    @staticmethod
    def _orthogonal_path(
        source: tuple[float, float],
        destination: tuple[float, float],
        waypoints: list[tuple[float, float]],
    ) -> list[tuple[float, float]]:
        """
        Build a Manhattan/orthogonal route through user waypoints.

        Waypoints are easy-to-drag control points. The displayed line always
        remains horizontal/vertical even if a waypoint is moved diagonally.
        """
        path: list[tuple[float, float]] = [source]
        current_x, current_y = source

        for waypoint_x, waypoint_y in waypoints:
            if abs(waypoint_x - current_x) > 0.01:
                path.append((waypoint_x, current_y))
                current_x = waypoint_x
            if abs(waypoint_y - current_y) > 0.01:
                path.append((current_x, waypoint_y))
                current_y = waypoint_y

        destination_x, destination_y = destination
        if abs(destination_x - current_x) > 0.01:
            path.append((destination_x, current_y))
            current_x = destination_x
        if abs(destination_y - current_y) > 0.01:
            path.append((current_x, destination_y))

        # Remove consecutive duplicate points.
        cleaned: list[tuple[float, float]] = []
        for point in path:
            if not cleaned or point != cleaned[-1]:
                cleaned.append(point)
        return cleaned

    @staticmethod
    def _distance_to_segment(
        point: tuple[float, float],
        start: tuple[float, float],
        end: tuple[float, float],
    ) -> float:
        px, py = point
        x1, y1 = start
        x2, y2 = end

        dx = x2 - x1
        dy = y2 - y1
        if abs(dx) < 1e-9 and abs(dy) < 1e-9:
            return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5

        ratio = ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)
        ratio = max(0.0, min(1.0, ratio))
        nearest_x = x1 + ratio * dx
        nearest_y = y1 + ratio * dy
        return ((px - nearest_x) ** 2 + (py - nearest_y) ** 2) ** 0.5

    def _default_waypoints(
        self,
        source: tuple[float, float],
        destination: tuple[float, float],
    ) -> list[tuple[float, float]]:
        source_x, source_y = source
        destination_x, destination_y = destination
        middle_x = self._snap((source_x + destination_x) / 2)
        return [(middle_x, destination_y)]

    @staticmethod
    def _connection_label_position(path_points: list[tuple[float, float]]) -> tuple[float, float]:
        segments = list(zip(path_points, path_points[1:]))
        if not segments:
            return (0.0, 0.0)
        horizontal = [(s,e) for s,e in segments if abs(s[1]-e[1]) < 0.01]
        candidates = horizontal or segments
        start, end = max(candidates, key=lambda pair: (pair[1][0]-pair[0][0])**2 + (pair[1][1]-pair[0][1])**2)
        mx = (start[0]+end[0])/2
        my = (start[1]+end[1])/2
        return (mx, my-14) if abs(start[1]-end[1]) < 0.01 else (mx+12, my)

    def _draw_connection_label(self, block: FBDBlock, signal_name: str, path_points: list[tuple[float,float]], connection_id: str) -> None:
        canonical = signal_name
        address = self.model.signal_address(signal_name)
        role = self._semantic_pin_label(block, signal_name).split(":",1)[0]
        text = f"{canonical} [{address:04d}] → {role}"
        if len(text) > 46:
            text = text[:45] + "…"
        x,y = self._connection_label_position(path_points)
        text_item = self.canvas.create_text(x,y,text=text,anchor="center",font=("Consolas",7,"bold"),fill="#263238",tags=("connection_label",f"conn:{connection_id}",f"sig:{signal_name}"))
        bbox = self.canvas.bbox(text_item)
        if bbox:
            bg = self.canvas.create_rectangle(bbox[0]-3,bbox[1]-1,bbox[2]+3,bbox[3]+1,fill="#f4f4f4",outline="#c6c6c6",width=1,tags=("connection_label_background",f"conn:{connection_id}"))
            self.canvas.tag_lower(bg,text_item)

    def _draw_auto_wires(self, page: str) -> None:
        for block in self.model.blocks_by_page[page]:
            if block.kind == BlockKind.INPUT:
                continue

            visual_inputs = self.model.visual_inputs(block)
            for input_index, signal_name in enumerate(visual_inputs):
                producer = self._producer_center(page, signal_name)
                if producer is None:
                    continue

                destination = (
                    float(block.x),
                    float(self._input_terminal_y(block, input_index)),
                )
                connection_id = self._connection_id(
                    page,
                    block,
                    signal_name,
                    input_index,
                )

                manual_waypoints = self.wire_routes.get(connection_id)
                if manual_waypoints is None:
                    waypoints = self._default_waypoints(producer, destination)
                    manual = False
                else:
                    waypoints = list(manual_waypoints)
                    manual = True

                path_points = self._orthogonal_path(
                    producer,
                    destination,
                    waypoints,
                )

                coordinates = [
                    coordinate
                    for point in path_points
                    for coordinate in point
                ]

                item = self.canvas.create_line(
                    *coordinates,
                    fill=self.WIRE_OFF,
                    width=3,
                    joinstyle=tk.MITER,
                    capstyle=tk.BUTT,
                    tags=(
                        "wire",
                        f"conn:{connection_id}",
                        f"sig:{signal_name}",
                    ),
                )

                self.connection_geometry[connection_id] = {
                    "page": page,
                    "block": block,
                    "signal_name": signal_name,
                    "input_index": input_index,
                    "source": producer,
                    "destination": destination,
                    "waypoints": waypoints,
                    "manual": manual,
                    "path_points": path_points,
                    "canvas_item": item,
                }

                self._draw_connection_label(block, signal_name, path_points, connection_id)

    def _draw_selection_overlays(self) -> None:
        if not self.edit_mode.get():
            return
        if self.selected_wire_id in self.connection_geometry:
            geometry=self.connection_geometry[self.selected_wire_id]
            for index,(x,y) in enumerate(geometry["waypoints"]):
                self.canvas.create_rectangle(x-6,y-6,x+6,y+6,fill="#ffeb3b",outline="#5d4037",width=2,tags=("wire_waypoint",f"wirepoint:{self.selected_wire_id}:{index}"))
        page_blocks=self.model.blocks_by_page[self.current_page.get()]
        selected=[b for b in self.selected_blocks if b in page_blocks]
        for b in selected:
            primary=b is self.selected_block
            self.canvas.create_rectangle(b.x-3,b.y-3,b.x+b.w+3,b.y+b.h+3,outline=("#1976d2" if primary else "#5c6bc0"),width=(3 if primary else 2),dash=(() if primary else (4,2)),tags=("selection",))
        if (
            self.selected_block is not None
            and len(selected) == 1
            and self.selected_block.kind
            not in {BlockKind.INPUT, BlockKind.OUTPUT, BlockKind.FLAG}
        ):
            b=self.selected_block
            self.canvas.create_rectangle(b.x+b.w-7,b.y+b.h-7,b.x+b.w+7,b.y+b.h+7,fill="#1976d2",outline="white",width=1,tags=("resize_handle",f"resize:{b.block_id}"))
        if self.marquee_start is not None and self.marquee_current is not None:
            x1, y1 = self.marquee_start
            x2, y2 = self.marquee_current
            self.canvas.create_rectangle(
                min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2),
                fill="#90caf9", stipple="gray25", outline="#1565c0",
                width=2, dash=(6, 3), tags=("marquee_selection",),
            )
        for orientation, coordinate in self.snap_guides:
            if orientation == "v":
                self.canvas.create_line(
                    coordinate, 0, coordinate, 3200,
                    fill="#1976d2", width=1, dash=(4, 3), tags=("snap_guide",),
                )
            else:
                self.canvas.create_line(
                    0, coordinate, 3200, coordinate,
                    fill="#1976d2", width=1, dash=(4, 3), tags=("snap_guide",),
                )

    def _cancel_marquee_selection(self) -> None:
        if self.marquee_start is None:
            return
        self.marquee_start = None
        self.marquee_current = None
        self.selected_blocks = list(self.marquee_initial_selection)
        self.selected_block = self.selected_blocks[-1] if self.selected_blocks else None
        self.marquee_initial_selection = []
        self._draw_page()


    def _block_function_label(self, block: FBDBlock) -> str:
        """Return a clear function/type name for every displayed block."""
        special_functions = {
            "B_WB": "FORMULA: WET-BULB",
            "B_TARIFF_COST": "FORMULA: TARIFF COST",
            "B_REF_LEVEL": "FORMULA: REFRIGERANT LEVEL",
            "B_REF_STATUS": "FORMULA: REFRIGERANT STATUS",
            "B_FAN_PCT": "FORMULA: PERCENT CHANGE",
            "B_TOTAL_PCT": "FORMULA: PERCENT CHANGE",
            "B_DT_PCT": "FORMULA: PERCENT CHANGE",
            "B_CAPTURE_DT_BASELINE": "FORMULA: SAMPLE / HOLD",
            "B_CAPTURE_FAN_BASELINE": "FORMULA: SAMPLE / HOLD",
            "B_FILTER": "FORMULA: FILTER DIAGNOSTIC",
            "B_MODE_SP": "FORMULA: MODE → SETPOINT",
            "B_MODE_FAN": "FORMULA: MODE → FAN",
            "B_MODE_AC": "FORMULA: MODE → AC MODE",
            "B_MODE_ENABLE": "FORMULA: MODE → ENABLE",
            "B_MODE_SELECT": "PRIORITY SELECT",
        }
        if block.block_id in special_functions:
            return special_functions[block.block_id]

        labels = {
            BlockKind.INPUT: "INPUT TAG",
            BlockKind.OUTPUT: "OUTPUT TAG",
            BlockKind.FLAG: "FLAG_",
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
            BlockKind.SR: "SR LATCH",
            BlockKind.SELECT: "SELECT",
            BlockKind.FORMULA: "FORMULA",
            BlockKind.PT_LOOKUP: "R410A P-T LOOKUP",
        }
        return labels.get(block.kind, block.kind.value)

    def _semantic_pin_label(
        self,
        block: FBDBlock,
        signal_name: str,
    ) -> str:
        try:
            semantic_index = block.inputs.index(signal_name)
        except ValueError:
            semantic_index = 0

        roles: list[str]
        if block.kind in (BlockKind.ADD, BlockKind.SUB):
            roles = ["A", "B"]
        elif block.kind == BlockKind.DIV:
            roles = ["A", "B"] if len(block.inputs) >= 2 else ["A"]
        elif block.kind == BlockKind.MUL:
            roles = ["IN1", "IN2"]
        elif block.kind == BlockKind.MOVE:
            roles = ["IN"]
        elif block.kind in (BlockKind.GT, BlockKind.LT):
            roles = ["VALUE"]
        elif block.kind == BlockKind.SR:
            roles = ["S", "R"]
        elif block.kind == BlockKind.TON:
            roles = ["IN"]
        elif block.kind in (BlockKind.AND, BlockKind.OR):
            roles = [
                f"IN{index + 1}"
                for index in range(len(block.inputs))
            ]
        elif block.block_id == "B_WB":
            roles = ["TEMP", "RH"]
        elif block.block_id == "B_TARIFF_COST":
            roles = ["AC_KWH", "BASE_KWH", "PROFILE", "CUSTOM_RATE"]
        else:
            roles = [
                f"IN{index + 1}"
                for index in range(len(block.inputs))
            ]

        role = (
            roles[semantic_index]
            if semantic_index < len(roles)
            else f"IN{semantic_index + 1}"
        )
        display_name = self.model.display_signal_name(signal_name)
        return f"{role}: {display_name}"

    def _draw_block(self, b: FBDBlock) -> None:
        b.canvas_items.clear()

        # Tag-oriented blocks use one consistent footprint throughout the
        # editor, including generated and user-created FLAG references.
        if b.kind in {BlockKind.INPUT, BlockKind.OUTPUT, BlockKind.FLAG}:
            b.w = self.TAG_BLOCK_WIDTH
            b.h = self.TAG_BLOCK_HEIGHT

        fill = self.BLOCK
        if b.kind == BlockKind.INPUT:
            fill = "#e8eef8"
        elif b.kind == BlockKind.OUTPUT:
            fill = "#f0f5e9"
        elif b.kind == BlockKind.FLAG:
            fill = "#e6f4ff"

        rect = self.canvas.create_rectangle(
            b.x,
            b.y,
            b.x + b.w,
            b.y + b.h,
            fill=fill,
            outline=self.BORDER,
            width=2,
            tags=("block", f"block:{b.block_id}"),
        )
        b.canvas_items.append(rect)

        # Always show what the function actually is. This label is outside
        # the block so it remains readable even when the custom title differs.
        function_text = self.canvas.create_text(
            b.x + b.w / 2,
            b.y - 9,
            text=b.title,
            font=("Consolas", 7, "bold"),
            fill="#0d47a1",
            anchor="s",
            width=max(120, b.w),
            tags=("block_function", f"block:{b.block_id}"),
        )
        b.canvas_items.append(function_text)

        title_text = b.title
        if b.kind == BlockKind.FLAG and b.parameter:
            title_text = self.model.display_signal_name(str(b.parameter))

        title = self.canvas.create_text(
            b.x + b.w / 2,
            b.y + 13,
            text=title_text,
            font=("Consolas", 9, "bold"),
            tags=("block", f"block:{b.block_id}"),
        )
        b.canvas_items.append(title)

        value_text = self._block_value_text(b)
        val = self.canvas.create_text(
            b.x + b.w / 2,
            b.y + b.h / 2 + 3,
            text=value_text,
            font=("Consolas", 9),
            fill="#222222",
            tags=(
                "block",
                f"block:{b.block_id}",
                f"value:{b.block_id}",
            ),
        )
        b.canvas_items.append(val)

        address = self._block_tag_address(b)
        if address > 0:
            address_text = self.canvas.create_text(
                b.x + b.w - 6,
                b.y + b.h - 5,
                text=f"[{address:04d}]",
                anchor="se",
                font=("Consolas", 7, "bold"),
                fill="#555555",
                tags=("block", f"block:{b.block_id}"),
            )
            b.canvas_items.append(address_text)

        # Connection names are shown above the wire, not on the block.
        for index, input_signal_name in enumerate(self.model.visual_inputs(b)):
            terminal_y = self._input_terminal_y(b, index)
            self.canvas.create_oval(
                b.x-4, terminal_y-4, b.x+4, terminal_y+4,
                fill="#222222", outline="",
                tags=(
                    "terminal", "input_terminal", f"block:{b.block_id}",
                    f"inputterminal:{b.block_id}:{index}", f"sig:{input_signal_name}",
                ),
            )
        if b.output:
            center_y = b.y + b.h / 2
            self.canvas.create_oval(
                b.x+b.w-4, center_y-4, b.x+b.w+4, center_y+4,
                fill="#222222", outline="",
                tags=(
                    "terminal", "output_terminal", f"block:{b.block_id}",
                    f"outputterminal:{b.block_id}", f"sig:{b.output}",
                ),
            )

    def _block_value_text(self, b: FBDBlock) -> str:
        if b.kind == BlockKind.FLAG and b.output:
            source = self.model.signals[str(b.parameter)]
            return self._format_signal(source)

        if b.kind == BlockKind.INPUT and b.output:
            return self._format_signal(self.model.signals[b.output])

        if b.kind == BlockKind.OUTPUT and b.inputs:
            return self._format_signal(self.model.signals[b.inputs[0]])

        if b.output and b.output in self.model.signals:
            return self._format_signal(self.model.signals[b.output])

        if b.kind in (BlockKind.GT, BlockKind.LT, BlockKind.DIV):
            return f"SP={b.parameter}"

        if b.kind == BlockKind.TON and b.timer:
            return f"ET={b.timer.elapsed_s:.1f}s / PT={b.timer.preset_s:.0f}s"

        return ""

    def _block_tag_address(self, b: FBDBlock) -> int:
        """Return the address represented by a tag block or FLAG output."""
        if b.kind == BlockKind.INPUT and b.output:
            return self.model.signal_address(b.output)
        if b.kind == BlockKind.OUTPUT and b.inputs:
            return self.model.signal_address(b.inputs[0])
        if b.kind == BlockKind.FLAG and b.output:
            return self.model.signal_address(b.output)
        return 0

    @staticmethod
    def _format_signal(s: Signal) -> str:
        if s.data_type == DataType.BOOL:
            return "TRUE" if bool(s.value) else "FALSE"
        if s.data_type == DataType.REAL:
            try:
                return f"{float(s.value):.2f}"
            except Exception:
                return str(s.value)
        return str(s.value)

    def _refresh(self) -> None:
        page = self.current_page.get()
        logic_live = bool(self.running)

        # Update block values and colors
        for b in self.model.blocks_by_page[page]:
            value_tag = f"value:{b.block_id}"
            ids = self.canvas.find_withtag(value_tag)
            if ids:
                self.canvas.itemconfigure(ids[0], text=self._block_value_text(b))

            represented_name = (
                b.inputs[0]
                if b.kind == BlockKind.OUTPUT and b.inputs
                else b.output
            )
            sig = self.model.signals.get(represented_name or "")
            is_boolean = bool(sig and sig.data_type == DataType.BOOL)
            active = bool(sig.value) if is_boolean and sig is not None else False

            rects = self.canvas.find_withtag(f"block:{b.block_id}")
            if rects:
                normal_fill = (
                    "#e8eef8" if b.kind == BlockKind.INPUT else
                    "#f0f5e9" if b.kind == BlockKind.OUTPUT else
                    "#e6f4ff" if b.kind == BlockKind.FLAG else
                    self.BLOCK
                )
                active_fill = (
                    "#c7e9e7" if b.kind == BlockKind.INPUT else
                    "#dcedc8" if b.kind == BlockKind.OUTPUT else
                    "#bfe8f2" if b.kind == BlockKind.FLAG else
                    self.BLOCK_ACTIVE
                )
                fill = active_fill if active else normal_fill
                outline = self.WIRE_ON if active else self.WIRE_OFF if is_boolean else self.BORDER
                if not logic_live:
                    fill = "#e2e2e2"
                    outline = "#888888"
                self.canvas.itemconfigure(
                    rects[0], fill=fill, outline=outline,
                    width=3 if is_boolean else 2,
                )

        # Update wire colors
        for item in self.canvas.find_withtag("wire"):
            tags = self.canvas.gettags(item)
            sig_tag = next((t for t in tags if t.startswith("sig:")), None)
            if not sig_tag:
                continue
            name = sig_tag.split(":", 1)[1]
            sig = self.model.signals.get(name)
            is_boolean = bool(sig and sig.data_type == DataType.BOOL)
            active = bool(sig.value) if is_boolean and sig is not None else False

            self.canvas.itemconfigure(
                item,
                fill=("#888888" if not logic_live else (
                    self.WIRE_ON if active
                    else self.WIRE_OFF if is_boolean
                    else self.WIRE_ANALOG
                )),
                width=3,
            )

        # Terminals follow the exact same Boolean color rule as their wires.
        for item in self.canvas.find_withtag("terminal"):
            tags = self.canvas.gettags(item)
            sig_tag = next((tag for tag in tags if tag.startswith("sig:")), None)
            if sig_tag is None:
                continue
            signal = self.model.signals.get(sig_tag.split(":", 1)[1])
            color = "#888888" if not logic_live else self.WIRE_ANALOG
            if logic_live and signal is not None and signal.data_type == DataType.BOOL:
                color = self.WIRE_ON if bool(signal.value) else self.WIRE_OFF
            self.canvas.itemconfigure(item, fill=color)

        self._refresh_signal_tree()
        self._refresh_control_status()
        self._update_sim_clock()
        self._refresh_alarm_history_window()

    def _refresh_signal_tree(self) -> None:
        selected = self.signal_tree.selection()
        self.signal_tree.delete(*self.signal_tree.get_children())

        groups = {
            "Analog Inputs (AI)": [],
            "Digital Inputs (DI)": [],
            "Command Control": [],
            "Configuration": [],
            "Calculated": [],
            "Status / Alarms": [],
            "Command Outputs": [],
        }

        calculated_names = {
            "DELTA_T", "KW", "KWH", "COST", "SAT_TEMP", "SUPERHEAT",
            "SH_DEVIATION", "WET_BULB", "REFRIG_LEVEL_EST_PCT",
            "REFRIG_LEVEL_STATUS", "TOTAL_POWER_W", "FAN_POWER_DIFF_W",
            "FAN_POWER_CHANGE_PCT", "TOTAL_POWER_DIFF_W",
            "TOTAL_POWER_CHANGE_PCT", "DELTA_T_DIFF_C",
            "DELTA_T_CHANGE_PCT",
        }
        command_output_names = {
            "ACTIVE_MODE", "FINAL_SP", "FINAL_FAN", "FINAL_MODE",
            "HVAC_ENABLE_CMD", "SMART_CONTROL_ACTIVE", "WATER_TRIP",
            "PERMISSIVE_TO_START", "RESTART_REQUIRED",
            "HVAC_RUNNING", "COMPRESSOR_RUNNING", "COOLING_DEMAND",
            "COMPRESSOR_LOCKOUT", "ACTUAL_FAN_SPEED", "FAN_MAX",
        }
        command_control_names = {
            "SMART_MODE", "LOGIC_BYPASS", "AC_RUN_COMMAND",
            "ALARM_RESET", "FILTER_RESET", "NORMAL_SETPOINT",
            "NORMAL_FAN", "NORMAL_MODE", "SAFETY_RESET",
            "SIM_LOW_PRESSURE_FAULT", "SIM_OVERCURRENT_FAULT",
            "SIM_HIGH_PRESSURE_FAULT", "SIM_HIGH_DISCHARGE_TEMP_FAULT",
            "SIM_ANTI_FREEZE_FAULT", "SIM_SENSOR_FAULT",
        }
        analog_input_names = {
            "RETURN_AIR_TEMP", "SUPPLY_AIR_TEMP", "SUCTION_PRESSURE",
            "DISCHARGE_PRESSURE",
            "SUCTION_TEMP", "ROOM_TEMP", "HUMIDITY", "CURRENT",
            "MAX_CURRENT_LIMIT", "VOLTAGE", "POWER_FACTOR",
            "MONTHLY_BASE_KWH", "CUSTOM_TARIFF_RATE", "TARGET_SH",
            "LOW_PRESSURE_TRIP_LIMIT", "REFRIG_LEVEL_SENSITIVITY",
            "HIGH_PRESSURE_TRIP_LIMIT", "HIGH_DISCHARGE_TEMP_TRIP_LIMIT",
            "ANTI_FREEZE_TRIP_LIMIT",
            "FAN_POWER", "BASELINE_FAN_POWER", "BASELINE_DELTA_T",
            "BASELINE_TOTAL_POWER_W", "NORMAL_SETPOINT", "OUTDOOR_TEMP",
            "DISCHARGE_TEMP",
        }
        digital_input_names = {
            "PRESENCE",
            "LOCATION_AWAY", "LOCATION_IN_ZONE", "LOCATION_HOME",
            "DOOR_OPEN", "WINDOW_OPEN", "NO_FATAL", "SMART_MODE",
            "LOGIC_BYPASS", "DRAIN_LEVEL_HIGH", "ALARM_RESET", "FILTER_RESET",
        }
        text_input_names = {
            "TARIFF_PROFILE", "THERMOSTAT_DIFFERENTIAL",
            "COMPRESSOR_MIN_ON_S", "COMPRESSOR_MIN_OFF_S",
        }

        for name, sig in self.model.signals.items():
            if name.startswith(("_", "REF_")):
                continue
            if name in command_control_names:
                groups["Command Control"].append(sig)
            elif name in command_output_names:
                groups["Command Outputs"].append(sig)
            elif name in calculated_names:
                groups["Calculated"].append(sig)
            elif name in analog_input_names:
                groups["Analog Inputs (AI)"].append(sig)
            elif name in digital_input_names:
                groups["Digital Inputs (DI)"].append(sig)
            elif name in text_input_names:
                groups["Configuration"].append(sig)
            else:
                groups["Status / Alarms"].append(sig)

        for group, signals in groups.items():
            parent = self.signal_tree.insert("", "end", text=group, open=True)
            for sig in sorted(signals, key=lambda s: s.name):
                self.signal_tree.insert(
                    parent, "end",
                    iid=f"signal::{sig.name}",
                    text=sig.name,
                    values=(f"{int(sig.address):04d}", self._format_signal(sig), sig.unit)
                )

    def _choose_command_text(
        self,
        signal_name: str,
        current: str,
    ) -> Optional[str]:
        choices = {
            "NORMAL_FAN": ("AUTO", "LOW", "MEDIUM", "HIGH"),
            "NORMAL_MODE": ("OFF", "COOLING", "DRY", "FAN", "AUTO"),
        }.get(signal_name)
        if choices is None:
            return simpledialog.askstring(
                "Command Control", signal_name,
                initialvalue=current, parent=self,
            )
        dialog = tk.Toplevel(self)
        dialog.title(signal_name)
        dialog.transient(self)
        dialog.grab_set()
        value = tk.StringVar(value=current)
        ttk.Label(dialog, text=f"Select {signal_name}:").pack(anchor="w", padx=14, pady=(14, 5))
        combo = ttk.Combobox(dialog, textvariable=value, values=choices, state="readonly", width=24)
        combo.pack(padx=14, pady=5)
        result: dict[str, Optional[str]] = {"value": None}
        def apply() -> None:
            result["value"] = value.get()
            dialog.destroy()
        buttons = ttk.Frame(dialog)
        buttons.pack(anchor="e", padx=14, pady=(8, 14))
        ttk.Button(buttons, text="Apply", command=apply).pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side=tk.LEFT, padx=4)
        dialog.wait_window()
        return result["value"]

    def _signal_tree_double_click(self, event: tk.Event) -> None:
        item_id = self.signal_tree.identify_row(event.y)
        if not item_id.startswith("signal::"):
            return
        signal_name = item_id.split("::", 1)[1]
        signal = self.model.signals.get(signal_name)
        if signal is None:
            return

        command_controls = {
            "SMART_MODE", "LOGIC_BYPASS", "AC_RUN_COMMAND",
            "ALARM_RESET", "FILTER_RESET", "NORMAL_SETPOINT",
            "NORMAL_FAN", "NORMAL_MODE", "TARIFF_PROFILE", "SAFETY_RESET",
            "SIM_LOW_PRESSURE_FAULT", "SIM_OVERCURRENT_FAULT",
            "SIM_HIGH_PRESSURE_FAULT", "SIM_HIGH_DISCHARGE_TEMP_FAULT",
            "SIM_ANTI_FREEZE_FAULT", "SIM_SENSOR_FAULT",
        }
        if signal_name not in command_controls:
            return

        if signal_name in {"ALARM_RESET", "SAFETY_RESET"}:
            self.reset_alarms()
            return
        if signal_name == "FILTER_RESET":
            self.capture_filter_baseline()
            return
        if signal_name == "SMART_MODE":
            self.control_mode.set("SMART")
            self._apply_control_mode()
            return
        if signal_name == "LOGIC_BYPASS":
            self.control_mode.set("BYPASS")
            self._apply_control_mode()
            return
        if signal_name == "AC_RUN_COMMAND":
            self.toggle_ac_run_command()
            return

        if signal.data_type == DataType.BOOL:
            signal.value = not bool(signal.value)
        elif signal.data_type == DataType.REAL:
            value = simpledialog.askfloat(
                "Command Control",
                f"{signal.name} ({signal.unit})",
                initialvalue=float(signal.value),
                parent=self,
            )
            if value is None:
                return
            try:
                signal.value = validate_signal_value(signal.name, value)
            except ValueError as exc:
                messagebox.showerror("Invalid Command", str(exc), parent=self)
                return
        else:
            if signal_name == "TARIFF_PROFILE":
                value = self._choose_tariff_profile(str(signal.value))
            else:
                value = self._choose_command_text(signal_name, str(signal.value))
            if value is None:
                return
            signal.value = value

        self.dirty = True
        self.model.execute_scan(0.01)
        self._capture_monitoring()
        self._refresh()
        self.status.configure(text=f"Command updated: {signal_name}")

    def _find_block_at(self, x: float, y: float) -> Optional[FBDBlock]:
        page = self.current_page.get()
        for b in reversed(self.model.blocks_by_page[page]):
            if b.x <= x <= b.x+b.w and b.y <= y <= b.y+b.h:
                return b
        return None

    @staticmethod
    def _blocks_inside_rectangle(
        blocks: list[FBDBlock],
        start: tuple[float, float],
        end: tuple[float, float],
    ) -> list[FBDBlock]:
        left, right = sorted((start[0], end[0]))
        top, bottom = sorted((start[1], end[1]))
        return [
            block for block in blocks
            if block.x >= left and block.y >= top
            and block.x + block.w <= right and block.y + block.h <= bottom
        ]

    def _nearest_input_terminal(
        self, x: float, y: float, radius: float = 24.0,
    ) -> Optional[tuple[FBDBlock, int, float, float]]:
        nearest: Optional[tuple[FBDBlock, int, float, float]] = None
        best_distance = radius * radius
        for block in self.model.blocks_by_page[self.current_page.get()]:
            if block is self.drag_connection_source:
                continue
            for visual_index, _name in enumerate(self.model.visual_inputs(block)):
                terminal_x = float(block.x)
                terminal_y = float(self._input_terminal_y(block, visual_index))
                distance = (terminal_x - x) ** 2 + (terminal_y - y) ** 2
                if distance <= best_distance:
                    best_distance = distance
                    nearest = (block, visual_index, terminal_x, terminal_y)
        return nearest

    def _semantic_input_index(self, block: FBDBlock, visual_index: int) -> int:
        visual_inputs = self.model.visual_inputs(block)
        signal_name = visual_inputs[visual_index]
        occurrence = sum(1 for name in visual_inputs[:visual_index + 1] if name == signal_name)
        matches = [index for index,name in enumerate(block.inputs) if name == signal_name]
        return matches[min(occurrence - 1, len(matches) - 1)]

    def _canvas_click(self, event: tk.Event) -> None:
        if not self.edit_mode.get():
            self.selected_block=None; self.selected_blocks=[]; self.selected_wire_id=None; self.drag_block=None; self.drag_wire_point=None; self.resize_block=None
            return
        x,y=self._event_model_xy(event); tags=self._current_canvas_tags(); multi=bool(event.state & 0x0005)
        output_terminal = self._tag_value(tags, "outputterminal:")
        if output_terminal:
            source = self._find_block_by_id(output_terminal)
            if source is None or not source.output:
                return
            self.drag_connection_source = source
            self.drag_connection_target = None
            self._pending_undo_snapshot = self._snapshot_state()
            self.drag_block = None; self.drag_wire_point = None; self.resize_block = None
            self.selected_block = source; self.selected_blocks = [source]
            self.status.configure(text="Drag the output point onto the required input point")
            return
        wirepoint=self._tag_value(tags,"wirepoint:")
        if wirepoint:
            connection_id,index_text=wirepoint.rsplit(":",1)
            try: index=int(index_text)
            except ValueError: return
            self._pending_undo_snapshot=self._snapshot_state(); self._interactive_changed=False
            self._ensure_manual_route(connection_id); self.selected_wire_id=connection_id; self.selected_block=None; self.selected_blocks=[]; self.drag_wire_point=(connection_id,index); self.drag_block=None; self.resize_block=None
            return
        resize_id=self._tag_value(tags,"resize:")
        if resize_id:
            b=self._find_block_by_id(resize_id)
            if b is None: return
            self._pending_undo_snapshot=self._snapshot_state(); self._interactive_changed=False
            self.selected_block=b; self.selected_blocks=[b]; self.selected_wire_id=None; self.resize_block=b; self.drag_block=None; self.drag_wire_point=None
            return
        connection_id=self._tag_value(tags,"conn:")
        if connection_id:
            self.selected_wire_id=connection_id; self.selected_block=None; self.selected_blocks=[]; self.drag_block=None; self.resize_block=None; self.drag_wire_point=None; self._draw_page(); return
        b=self._find_block_at(x,y)
        if b is not None:
            if multi:
                if b in self.selected_blocks:
                    self.selected_blocks.remove(b); self.selected_block=(self.selected_blocks[-1] if self.selected_blocks else None); self.drag_block=None; self.drag_group_origins={}; self._draw_page(); return
                self.selected_blocks.append(b)
            elif b not in self.selected_blocks:
                self.selected_blocks=[b]
            self.selected_block=b; self.selected_wire_id=None; self.drag_block=b; self.drag_start=(x,y)
            self.drag_group_origins={s.block_id:(s.x,s.y) for s in self.selected_blocks}
            self._pending_undo_snapshot=self._snapshot_state(); self._interactive_changed=False; self.resize_block=None; self.drag_wire_point=None; self._draw_page(); return
        self.marquee_start=(x,y); self.marquee_current=(x,y); self.marquee_additive=multi
        self.marquee_initial_selection=list(self.selected_blocks) if multi else []
        if not multi:
            self.selected_block=None; self.selected_blocks=[]
        self.selected_wire_id=None; self.drag_block=None; self.drag_group_origins={}; self.resize_block=None; self.drag_wire_point=None; self._draw_page()


    def _choose_tariff_profile(self, current: str) -> Optional[str]:
        dialog = tk.Toplevel(self)
        dialog.title("Select Electricity Tariff")
        dialog.transient(self)
        dialog.grab_set()
        dialog.resizable(False, False)
        dialog.iconphoto(True, self._app_icon)

        value = tk.StringVar(value=current)
        ttk.Label(
            dialog,
            text="Electricity tariff profile:",
        ).pack(anchor="w", padx=14, pady=(14, 6))

        combo = ttk.Combobox(
            dialog,
            textvariable=value,
            values=self.model.TARIFF_PROFILES,
            state="readonly",
            width=42,
        )
        combo.pack(padx=14, pady=6)
        combo.focus_set()

        result: dict[str, Optional[str]] = {"value": None}

        def apply() -> None:
            result["value"] = value.get()
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.pack(anchor="e", padx=14, pady=(8, 14))
        ttk.Button(buttons, text="Apply", command=apply).pack(
            side=tk.LEFT,
            padx=4,
        )
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.LEFT,
            padx=4,
        )

        dialog.wait_window()
        return result["value"]

    def _formula_text(self, block: FBDBlock) -> str:
        formulas = {
            "B_WB": "Wet Bulb = T·atan(0.151977·√(RH+8.313659)) + atan(T+RH) - atan(RH-1.676331) + 0.00391838·RH^1.5·atan(0.023101·RH) - 4.686035",
            "B_TARIFF_COST": "AC Cost = Bill(BASE_KWH + AC_KWH) - Bill(BASE_KWH)",
            "B_REF_LEVEL": "SH Deviation = Actual Superheat - Target Superheat\nEstimated Refrigerant Level % = 100 - (SH Deviation × Sensitivity)",
            "B_REF_STATUS": "Level > 110%: POSSIBLE OVERCHARGE\n90–110%: NORMAL\n75–89%: SLIGHTLY LOW\n50–74%: LOW\n<50%: VERY LOW",
            "B_FAN_PCT": "Fan Power Change % = (Current Fan W - Baseline Fan W) / |Baseline Fan W| × 100",
            "B_TOTAL_PCT": "Total Power Change % = (Current Total W - Baseline Total W) / |Baseline Total W| × 100",
            "B_DT_PCT": "Delta-T Change % = (Current Delta-T - Baseline Delta-T) / |Baseline Delta-T| × 100",
            "B_FILTER_CAPTURE_ALLOWED": "Accepted only on FILTER_RESET rising edge while compressor runs, fan is HIGH, Fan W is valid, and Delta-T ≥ 3 C",
            "B_FILTER_CAPTURE_REJECTED": "FILTER_RESET rising edge AND NOT FILTER_CAPTURE_ALLOWED",
            "B_CAPTURE_DT_BASELINE": "On accepted filter capture: BASELINE_DELTA_T := current DELTA_T",
            "B_CAPTURE_FAN_BASELINE": "On accepted filter capture: BASELINE_FAN_POWER := current FAN_POWER",
            "B_FILTER": "Filter = FAN_MAX AND NOT LOW_REFRIG_ALARM AND |DELTA_T_CHANGE_PCT| ≥ 15% AND (|FAN_POWER_CHANGE_PCT| ≥ 10% OR |TOTAL_POWER_CHANGE_PCT| ≥ 10%)",
            "B_SENSOR_FAULT": "Fault if a critical sensor is non-finite or outside its engineering range",
            "B_PT_VALID": "TRUE only when suction pressure is inside the R410A P-T lookup range",
            "B_MODE_SP": "Maintain Min = Normal + 2 C; Pre-cooling = Normal - 2 C; bounded to 16..30 C",
            "B_MODE_FAN": "Maintain/Dry = LOW; Pre-cooling = HIGH; trip/idle = OFF; otherwise NORMAL_FAN",
            "B_MODE_AC": "Dry = DRY; Maintain/Pre-cooling = COOLING; trip/idle = OFF; otherwise NORMAL_MODE",
            "B_MODE_ENABLE": "HVAC_ENABLE_CMD = AC_RUN_COMMAND AND active mode is not trip/idle",
        }
        return formulas.get(block.block_id, "This FORMULA block is implemented in logic_model.py.")

    def _show_formula_dialog(self, block: FBDBlock) -> None:
        dialog = tk.Toplevel(self)
        dialog.title(f"Formula - {block.title}")
        dialog.transient(self)
        dialog.geometry("680x500")
        dialog.iconphoto(True,self._app_icon)
        ttk.Label(dialog,text=f"{block.block_id} | {self._block_function_label(block)}",font=("Segoe UI",11,"bold")).pack(anchor="w",padx=14,pady=(14,6))
        formula_box=tk.Text(dialog,height=9,wrap=tk.WORD,font=("Consolas",10),relief=tk.SOLID,borderwidth=1)
        formula_box.pack(fill=tk.X,padx=14,pady=6)
        formula_box.insert("1.0",self._formula_text(block)); formula_box.configure(state=tk.DISABLED)
        ttk.Label(dialog,text="Current tags and values:",font=("Segoe UI",10,"bold")).pack(anchor="w",padx=14,pady=(10,4))
        values=tk.Text(dialog,height=10,wrap=tk.NONE,font=("Consolas",9),relief=tk.SOLID,borderwidth=1)
        values.pack(fill=tk.BOTH,expand=True,padx=14,pady=6)
        lines=[]
        for i,name in enumerate(block.inputs,1):
            canonical=self.model.display_signal_name(name); sig=self.model.signals.get(canonical)
            if sig: lines.append(f"IN{i}: {canonical} [{int(sig.address):04d}] = {self._format_signal(sig)} {sig.unit}".rstrip())
        if block.output:
            canonical=self.model.display_signal_name(block.output); sig=self.model.signals.get(canonical)
            if sig: lines += ["",f"OUT: {canonical} [{int(sig.address):04d}] = {self._format_signal(sig)} {sig.unit}".rstrip()]
        values.insert("1.0","\n".join(lines)); values.configure(state=tk.DISABLED)
        ttk.Button(dialog,text="Close",command=dialog.destroy).pack(anchor="e",padx=14,pady=(4,14))

    def _canvas_double_click(self, event: tk.Event) -> None:
        x, y = self._event_model_xy(event)
        if self.edit_mode.get():
            connection_id = self._tag_value(self._current_canvas_tags(), "conn:")
            if connection_id:
                self._add_wire_waypoint(connection_id, x, y)
                self.status.configure(text="Route point added - drag the blue handle to reshape the wire")
                return
        block = self._find_block_at(x, y)
        if block is None:
            return
        if block.kind == BlockKind.FORMULA:
            self.drag_block = None
            self._show_formula_dialog(block)
            return
        if block.kind != BlockKind.INPUT or not block.output:
            return

        self.drag_block = None
        signal = self.model.signals[block.output]

        if signal.data_type == DataType.BOOL:
            if signal.name == "FILTER_RESET":
                self.capture_filter_baseline()
                return

            new_value = not bool(signal.value)

            if signal.name == "SMART_MODE":
                self.model.signals["SMART_MODE"].value = new_value
                self.model.signals["LOGIC_BYPASS"].value = not new_value
                self._sync_control_mode_from_signals()

            elif signal.name == "LOGIC_BYPASS":
                self.model.signals["LOGIC_BYPASS"].value = new_value
                self.model.signals["SMART_MODE"].value = not new_value
                self._sync_control_mode_from_signals()

            else:
                signal.value = new_value

            self.dirty = True
            self.model.execute_scan(0.01)
            self._capture_monitoring()
            self._refresh()

        elif signal.data_type == DataType.REAL:
            value = simpledialog.askfloat(
                "Edit REAL Input",
                f"{signal.name} [{int(signal.address):04d}] ({signal.unit})",
                initialvalue=float(signal.value),
                parent=self,
            )
            if value is not None:
                try:
                    signal.value = validate_signal_value(signal.name, value)
                except ValueError as exc:
                    messagebox.showerror("Invalid Input", str(exc), parent=self)
                    return
                self.dirty = True
                self.model.execute_scan(0.01)
                self._capture_monitoring()
                self._refresh()

        elif signal.data_type == DataType.TEXT:
            if signal.name == "TARIFF_PROFILE":
                value = self._choose_tariff_profile(str(signal.value))
            else:
                value = simpledialog.askstring(
                    "Edit Input",
                    signal.name,
                    initialvalue=str(signal.value),
                    parent=self,
                )

            if value is not None:
                signal.value = value
                self.dirty = True
                self.model.execute_scan(0.01)
                self._capture_monitoring()
                self._refresh()

    def _canvas_right_click(self, event: tk.Event) -> None:
        if not self.edit_mode.get():
            return

        x, y = self._event_model_xy(event)
        tags = self._current_canvas_tags()

        connection_id = self._tag_value(tags, "conn:")
        if connection_id:
            self.selected_wire_id = connection_id
            self.selected_block = None
            self.selected_blocks = []

            menu = tk.Menu(self, tearoff=False)
            menu.add_command(
                label="Add Route Point Here",
                command=lambda: self._add_wire_waypoint(
                    connection_id,
                    x,
                    y,
                ),
            )
            menu.add_command(
                label="Remove Nearest Route Point",
                command=lambda: self._remove_nearest_wire_waypoint(
                    connection_id,
                    x,
                    y,
                ),
            )
            menu.add_command(
                label="Reset Wire Route",
                command=lambda: self._reset_wire_route(connection_id),
            )
            menu.add_separator()
            menu.add_command(
                label="Delete Connection",
                command=lambda: self._disconnect_visible_connection(connection_id),
            )
            menu.add_separator()
            menu.add_command(
                label="Save Layout",
                command=lambda: self.save_layout(show_message=False),
            )
            menu.tk_popup(event.x_root, event.y_root)
            return

        block = self._find_block_at(x, y)
        if block is None:
            return

        if block not in self.selected_blocks:
            self.selected_blocks = [block]
        self.selected_block = block
        self.selected_wire_id = None

        menu = tk.Menu(self, tearoff=False)
        menu.add_command(
            label="Edit Logic...",
            command=self.edit_selected_block,
            state=(
                tk.DISABLED
                if (
                    block.protected
                    or (
                        block.kind == BlockKind.FLAG
                        and not block.user_created
                    )
                    or block.kind not in set(self.model.BLOCK_LIBRARY.values())
                )
                else tk.NORMAL
            ),
        )
        menu.add_command(
            label="Delete Block",
            command=self.delete_selected_block,
            state=(
                tk.DISABLED
                if (
                    block.protected
                    or (
                        block.kind == BlockKind.FLAG
                        and not block.user_created
                    )
                )
                else tk.NORMAL
            ),
        )
        menu.add_separator()
        menu.add_command(
            label="Connect / Disconnect Inputs...",
            command=lambda: self.connect_blocks_dialog(block),
            state=(tk.NORMAL if block.inputs else tk.DISABLED),
        )
        menu.add_command(
            label="Edit Input Connection Order",
            command=lambda: self.edit_connections(block),
            state=(
                tk.NORMAL
                if len(block.inputs) >= 2
                else tk.DISABLED
            ),
        )
        menu.add_command(
            label="Resize Block...",
            command=lambda: self.resize_block_dialog(block),
        )
        menu.add_separator()
        menu.add_command(
            label="Save Layout",
            command=lambda: self.save_layout(show_message=False),
        )
        menu.tk_popup(event.x_root, event.y_root)

    def _canvas_drag(self, event: tk.Event) -> None:
        if not self.edit_mode.get(): return
        x,y=self._event_model_xy(event)
        if self.drag_connection_source is not None:
            nearest = self._nearest_input_terminal(x, y)
            self.drag_connection_target = (
                (nearest[0], nearest[1]) if nearest is not None else None
            )
            end_x, end_y = (
                (nearest[2], nearest[3]) if nearest is not None else (x, y)
            )
            source = self.drag_connection_source
            factor = self.zoom_factor
            if self.connection_preview_item is not None:
                self.canvas.delete(self.connection_preview_item)
            self.connection_preview_item = self.canvas.create_line(
                (source.x + source.w) * factor,
                (source.y + source.h / 2) * factor,
                end_x * factor,
                end_y * factor,
                fill=(self.WIRE_ON if nearest is not None else "#1976d2"),
                width=4,
                dash=(6, 3),
                arrow=tk.LAST,
                tags=("connection_preview",),
            )
            return
        if self.marquee_start is not None:
            self.marquee_current=(x,y)
            enclosed=self._blocks_inside_rectangle(
                self.model.blocks_by_page[self.current_page.get()],
                self.marquee_start,
                (x,y),
            )
            combined=list(self.marquee_initial_selection)
            for block in enclosed:
                if block not in combined: combined.append(block)
            self.selected_blocks=combined
            self.selected_block=combined[-1] if combined else None
            self._draw_page()
            return
        if self.drag_wire_point is not None:
            connection_id,index=self.drag_wire_point; waypoints=self._ensure_manual_route(connection_id)
            if 0 <= index < len(waypoints):
                point=self._magnetic_wire_point(connection_id,index,x,y)
                if waypoints[index] != point: waypoints[index]=point; self._interactive_changed=True
                self.selected_wire_id=connection_id; self._draw_page()
            return
        if self.resize_block is not None:
            b=self.resize_block; nw=max(70,min(500,int(x-b.x))); nh=max(40,min(300,int(y-b.y)))
            if b.w!=nw or b.h!=nh: b.w=nw; b.h=nh; self._interactive_changed=True
            self.selected_block=b; self.selected_blocks=[b]; self._draw_page(); return
        if self.drag_block is not None and self.drag_group_origins:
            dx=int(x-self.drag_start[0]); dy=int(y-self.drag_start[1])
            dx,dy=self._magnetic_group_delta(dx,dy)
            for b in self.selected_blocks:
                origin=self.drag_group_origins.get(b.block_id)
                if origin is None: continue
                nx=max(0,origin[0]+dx); ny=max(45,origin[1]+dy)
                if b.x!=nx or b.y!=ny: b.x=nx; b.y=ny; self._interactive_changed=True
            self.selected_block=self.drag_block; self._draw_page()

    def _canvas_release(self, _event: tk.Event) -> None:
        if not self.edit_mode.get():
            self.drag_block=None; self.drag_group_origins={}; self.drag_wire_point=None; self.resize_block=None; self.drag_connection_source=None; self.drag_connection_target=None; self._pending_undo_snapshot=None; self._interactive_changed=False; return
        if self.drag_connection_source is not None:
            source = self.drag_connection_source
            target = self.drag_connection_target
            snapshot = self._pending_undo_snapshot
            if self.connection_preview_item is not None:
                self.canvas.delete(self.connection_preview_item)
            self.connection_preview_item = None
            self.drag_connection_source = None
            self.drag_connection_target = None
            self._pending_undo_snapshot = None
            if target is None:
                self.status.configure(text="Connection cancelled - drop on an input point")
                self._draw_page()
                return
            destination, visual_index = target
            semantic_index = self._semantic_input_index(destination, visual_index)
            try:
                self.model.connect_blocks(
                    self.current_page.get(), source.block_id,
                    destination.block_id, semantic_index,
                )
            except ValueError as exc:
                messagebox.showerror("Connect Blocks", str(exc), parent=self)
                self._draw_page()
                return
            self.wire_routes = {
                connection_id: points
                for connection_id,points in self.wire_routes.items()
                if f"|{destination.block_id}|" not in connection_id
            }
            if snapshot is not None:
                self._push_undo_snapshot(snapshot)
            self.selected_block = destination
            self.selected_blocks = [destination]
            self.dirty = True
            self.status.configure(text=f"Connected {source.block_id} to {destination.block_id} input {semantic_index + 1}")
            self._draw_page()
            return
        if self.marquee_start is not None:
            self.marquee_start=None; self.marquee_current=None; self.marquee_initial_selection=[]
            self.drag_block=None; self.drag_group_origins={}; self._draw_page()
            self.status.configure(text=f"Selected {len(self.selected_blocks)} block(s) - drag any selected block to move the group")
            return
        had_guides = bool(self.snap_guides)
        self.snap_guides = []
        if self._interactive_changed and self._pending_undo_snapshot is not None:
            self._push_undo_snapshot(self._pending_undo_snapshot)
        self.drag_block=None; self.drag_group_origins={}; self.drag_wire_point=None; self.resize_block=None; self._pending_undo_snapshot=None; self._interactive_changed=False
        if had_guides:
            self._draw_page()
