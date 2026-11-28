@echo off
rem Run by the scheduler every 30 minutes: fetch only the ETFs whose newest data has not arrived yet.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python run.py poll >> daily.log 2>&1
rem If this folder is linked to GitHub, upload the holdings that GitHub's servers cannot fetch themselves.
if not exist .git goto :eof
python run.py export >> daily.log 2>&1
git add extra >> daily.log 2>&1
git diff --cached --quiet -- extra && goto :eof
git commit -q -m "extra: holdings from local machine" -- extra >> daily.log 2>&1
git push -q origin main >> daily.log 2>&1
