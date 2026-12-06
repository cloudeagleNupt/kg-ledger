@echo off
rem KG-ICG daily anchor pipeline (Task Scheduler). LLM config read from repo .env.local by src/aml/llm.py.
rem 路径参数化：%~dp0.. = industry_chain；%~dp0..\.. = 仓库根
set IC=%~dp0..
set ROOT=%~dp0..\..
cd /d %IC%
if not exist output\logs mkdir output\logs
echo ===== %DATE% %TIME% ===== >> output\logs\anchor.log
%ROOT%\.venv\Scripts\python.exe -u run_anchor.py --days 2 --price-days 10 >> output\logs\anchor.log 2>&1
