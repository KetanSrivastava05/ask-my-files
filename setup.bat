@echo off
setlocal
rem ---------------------------------------------------------------
rem  Ask My Files - one-time setup
rem  Creates a private Python environment in %LOCALAPPDATA%\ask_my_files,
rem  installs the packages and downloads the small search model (~65 MB).
rem  After this, the app never uses the internet.
rem ---------------------------------------------------------------
set "HOME_DIR=%LOCALAPPDATA%\ask_my_files"
set "VENV=%HOME_DIR%\venv"

where python >nul 2>nul
if errorlevel 1 (
    echo Python 3.10+ is required. Install it from https://www.python.org/downloads/ and tick "Add to PATH".
    pause
    exit /b 1
)

if not exist "%VENV%\Scripts\python.exe" (
    echo Creating environment in "%VENV%" ...
    python -m venv "%VENV%" || goto :fail
)

rem Trust the same certificates Windows trusts (works behind HTTPS-scanning antivirus/proxies)
set "CA=%HOME_DIR%\ca-bundle.pem"
"%VENV%\Scripts\python.exe" "%~dp0scripts\win_ca_bundle.py" "%CA%" || goto :fail

echo Installing packages ...
"%VENV%\Scripts\python.exe" -m pip install --cert "%CA%" --upgrade pip
"%VENV%\Scripts\python.exe" -m pip install --cert "%CA%" -r "%~dp0requirements.txt" || goto :fail

echo Downloading the offline search model ...
set "REQUESTS_CA_BUNDLE=%CA%"
set "SSL_CERT_FILE=%CA%"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
"%VENV%\Scripts\python.exe" "%~dp0scripts\get_model.py" || goto :fail

echo.
echo Setup complete. Run start.bat to launch Ask My Files (it lives in the system tray).
exit /b 0

:fail
echo.
echo Setup failed - see the messages above.
pause
exit /b 1
