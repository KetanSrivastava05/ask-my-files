@echo off
set "PYW=%LOCALAPPDATA%\ask_my_files\venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
    echo Run setup.bat first.
    pause
    exit /b 1
)
start "" "%PYW%" "%~dp0main.py"
