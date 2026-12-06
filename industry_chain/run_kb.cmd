@echo off
rem 图谱服务启动器（多库模式）：PowerShell Start-Process 分离进程用，日志进 output\logs\
rem 路径参数化：%~dp0 = industry_chain；%~dp0.. = 仓库根
set IC=%~dp0
set ROOT=%~dp0..
set PYTHONPATH=%ROOT%\third_party\foundry-ontology-open;%ROOT%\src;%IC%\src
cd /d %IC%
%ROOT%\.venv\Scripts\python.exe -u serve_kb.py --port 8010 --dual-stack >> output\logs\kb_8010.out.log 2>&1
