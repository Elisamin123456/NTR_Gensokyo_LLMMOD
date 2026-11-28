@echo off
cd /d "%~dp0..\.."
python -m tools.llm_debug --start-game %*
