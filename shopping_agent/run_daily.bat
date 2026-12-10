@echo off
REM Daily run: research deals, build reports, write promo + video plans, email the reports.
REM Schedule this file with Windows Task Scheduler (see README.md, "Run it every morning").
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
if not exist logs mkdir logs
python shopping_agent.py daily >> logs\daily_run.log 2>&1
