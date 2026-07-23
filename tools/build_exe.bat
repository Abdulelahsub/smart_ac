@echo off
setlocal
cd /d "%~dp0\.."
python -m PyInstaller --noconfirm --onefile --windowed --name Smart_AC --icon assets\smart_ac_icon.ico --add-data "assets\hvac;assets\hvac" main.py
if errorlevel 1 (
    echo Build failed. Install the build dependency with: python -m pip install -r tools\requirements-build.txt
    pause
)
