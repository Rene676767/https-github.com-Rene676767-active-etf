@echo off
rem Registers a Windows scheduled task: every 30 minutes from 08:00 to 24:00, check for new ETF data.
schtasks /Create /TN "ActiveETF-Poll" /TR "wscript.exe \"%~dp0poll_hidden.vbs\"" /SC DAILY /ST 08:00 /RI 30 /DU 16:00 /F
echo.
echo Done. To remove it later, run remove_schedule.bat
pause
