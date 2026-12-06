@echo off
rem Thin shim: keep legacy entry points working; real launcher is the .ps1.
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0run_all_services.ps1"
