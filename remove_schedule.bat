@echo off
rem Removes the scheduled task created by install_schedule.bat.
schtasks /Delete /TN "ActiveETF-Poll" /F
pause
