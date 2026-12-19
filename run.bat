@echo off
rem Buzzer Studio launcher. The first run creates the Python environment.
rem   run.bat             the desktop app, in its own window
rem   run.bat --browser   the same page in the default browser (console stays open)
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Setting up, this takes a minute...
    python -m venv .venv || goto :failed
    .venv\Scripts\python.exe -m pip install --quiet -r requirements.txt || goto :failed
    .venv\Scripts\python.exe tools\make_shortcut.py
)
if "%~1"=="" (
    start "" .venv\Scripts\pythonw.exe -m app
) else (
    .venv\Scripts\python.exe -m app %*
)
goto :eof

:failed
echo.
echo Setup failed. Python 3.10 or newer must be installed and on the PATH.
pause
