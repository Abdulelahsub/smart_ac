@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if %errorlevel%==0 (
    python main.py
    goto :done
)

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 main.py
    goto :done
)

echo Python 3 was not found.
echo Install Python 3.11 or newer from python.org and enable "Add Python to PATH".
echo You can also build a standalone executable using tools\build_exe.bat.
pause
exit /b 1

:done
if errorlevel 1 pause
