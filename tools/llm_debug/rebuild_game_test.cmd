@echo off
cd /d "%~dp0..\.."
python -m tools.llm_debug.setup_runtime %*
if errorlevel 1 pause
