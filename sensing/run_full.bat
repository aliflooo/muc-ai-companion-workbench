@echo off
cd /d "%~dp0"
echo Running the sensing breadboard program (scan, power on, voltages, power off) - this window closes by itself.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_full.ps1"
echo.
echo Finished. Results are in full_run_output.json
timeout /t 10
