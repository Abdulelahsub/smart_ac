# Smart AC

Smart AC is an interactive split-air-conditioner simulation and control
application with live sensor readings, Function Block Diagram logic, safety
trips, alarms, trends, event history, Excel export, and desktop/mobile-style
control interfaces.

## Run

Double-click `run_smart_ac.bat`, or run:

```powershell
python main.py
```

Python 3.11 or newer is recommended. Pillow provides high-quality scaling for
the HVAC interface images.

## Build

Install the build requirements, then run:

```powershell
python -m pip install -r tools/requirements-build.txt
tools\build_exe.bat
```

The generated executable is named `Smart_AC.exe`.

## Tests

```powershell
python -m unittest discover -s tests -v
```

Detailed operating notes are available in [`docs/README.md`](docs/README.md).
