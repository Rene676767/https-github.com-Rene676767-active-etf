@echo off
rem Run by the scheduler every 30 minutes: fetch only the ETFs whose newest data has not arrived yet.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python run.py poll >> daily.log 2>&1
