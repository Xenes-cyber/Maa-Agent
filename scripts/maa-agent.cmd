@echo off
setlocal
set "MAA_AGENT_ROOT=%~dp0..\"
"%MAA_AGENT_ROOT%.venv\Scripts\python.exe" -m maa_agent %*
