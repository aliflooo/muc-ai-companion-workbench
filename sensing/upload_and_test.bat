@echo off
cd /d "%~dp0"
echo Uploading the sensing breadboard sketch to the Mega - this window closes by itself.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0upload_and_test.ps1"
echo.
echo Finished. Results are in upload_log.txt and selftest_output.txt
timeout /t 15
