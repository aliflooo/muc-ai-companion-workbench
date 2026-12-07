@echo off
cd /d "%~dp0"
echo Running the self-test and a scan on the Mega (no upload) - this window closes by itself.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0upload_and_test.ps1" -TestOnly
echo.
echo Finished. Results are in selftest_output.txt
timeout /t 10
