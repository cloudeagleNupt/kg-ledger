@echo off
rem KG-ICG daily morning pipeline (Task Scheduler). LLM config read from repo .env.local by src/aml/llm.py.
rem 路径参数化：%~dp0.. = industry_chain；%~dp0..\.. = 仓库根
set IC=%~dp0..
set ROOT=%~dp0..\..
cd /d %IC%
if not exist output\logs mkdir output\logs
echo ===== %DATE% %TIME% ===== >> output\logs\morning.log
%ROOT%\.venv\Scripts\python.exe -u run_morning.py >> output\logs\morning.log 2>&1
