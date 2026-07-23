# Smart AC

An interactive Smart AC simulation, control, monitoring, and Function Block
Diagram application.

## Run

Double-click `run_smart_ac.bat`, or run `python main.py` with Python 3.11+.
The source version can run with Tkinter alone; Pillow provides high-quality
front-end image scaling. To build a standalone Windows executable, install
`tools/requirements-build.txt` and run `tools/build_exe.bat`.

## Project safety

The built-in program is kept in source code. User work is saved separately as
`projects/smart_ac_user_project_v12_embedded.json`. Save is atomic and an existing file is copied
to `projects/backups/` before replacement. **Save As** can create additional project files.

## Operator features

- RUN, STOP/Pause, and STEP (single scan).
- Dashboard with current commands, decision reason, alarm history, and trends.
- Interactive HVAC front end with room, indoor-unit, and outdoor-unit views.
  The remote controls AC power, setpoint, fan speed, operating mode, Smart
  control, and alarm reset. All displays read directly from the live FBD model.
- Box-select blocks by dragging on empty edit-canvas space, then move them as a group.
- Move selected blocks with the arrow keys (1 px) or Shift+Arrow (10 px).
- Magnetic snapping aligns block edges, centers, and connection-terminal levels;
  wire route points also snap to nearby straight-line axes and show blue guides.
- `ALIGN BLOCKS` provides edge, center, and distribution alignment tools.
- Double-click a wire to add draggable route points; right-click to remove or reset them.
- Connection lines are red for FALSE/inactive and green for TRUE/active at one
  consistent thickness. Active blocks use a green outline and type-specific fill.
- The approved 274-block layout and five manual wire routes are embedded in
  Python code and restored by `RESET LAYOUT`; no external layout is required.
- Sidebar `Command Control` items can be operated by double-clicking, including
  smart/bypass, AC run command, alarm/filter reset, setpoint, fan, and AC mode.
- Record every visible process tag every five simulated program minutes for the
  complete application session, without silent row truncation, and export the
  history to a formatted Excel workbook with `Readings` and `Signal Dictionary`
  worksheets. The export includes both `SIM_TIME` and `SIM_TIME_S`.
- Dedicated `Trips` and `Permissive To Start` FBD pages. Fatal, drain-level,
  low-suction-pressure, and overcurrent trips latch shutdown. When a trip clears,
  the AC remains IDLE until the operator uses `RESET TRIPS / ALARMS` in Dashboard.
- Strict process-input ranges and Boolean parsing.
- Dependency-ordered FBD execution with cycle warnings.
- Correct engineering units for calculated values.
- Undo, Save As, wire routing, zoom, and editable blocks.

## Tests

Run `python -m unittest discover -s tests -v`.

## Engineering note

The refrigerant level percentage is a diagnostic indication derived from
superheat deviation. It is not a direct measurement of refrigerant mass and
must not be used alone to authorize charging or recovery work.
