@echo off
rem Daily update for the scheduler: fetch holdings, fill missed days, rebuild the dashboard.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
echo ==== %date% %time% ==== >> daily.log
python run.py daily >> daily.log 2>&1
