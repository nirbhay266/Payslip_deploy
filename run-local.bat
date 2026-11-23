@echo off
cd /d "%~dp0"
title Z-Nxt Payslip - Local Server
echo ==================================================
echo    Z-Nxt Payslip  -  Local Test Server
echo ==================================================
echo.

REM --- Select an installed Python and validate any existing venv ---
set "PYTHON_CMD=py -3"
py -3 --version >nul 2>&1
if errorlevel 1 set "PYTHON_CMD=python"
%PYTHON_CMD% --version >nul 2>&1
if errorlevel 1 goto no_python

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" --version >nul 2>&1
  if not errorlevel 1 goto venv_ready
)

echo Setting up the Python environment... it may take 2-3 minutes.
echo.
%PYTHON_CMD% -m venv --clear .venv
if errorlevel 1 goto setup_failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto setup_failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto setup_failed
echo.
echo Setup complete.
echo.

:venv_ready

set PORT=8000
echo The server is starting...
echo It will open in the browser:  http://127.0.0.1:8000
echo Login details are in ADMIN-GUIDE.md (change the password after your first login).
echo.
echo (Press Ctrl + C in this window to stop it)
echo.

REM Open the browser after 3 seconds
start "" /min cmd /c "timeout /t 3 >nul & start http://127.0.0.1:8000"

".venv\Scripts\python.exe" wsgi.py
pause
exit /b

:no_python
echo Python 3 was not found. Install Python 3 and run this file again.
pause
exit /b 1

:setup_failed
echo Python environment setup failed. Check the error above and try again.
pause
exit /b 1
