@echo off
setlocal
pushd "%~dp0\..\..\backend"
".venv\Scripts\python.exe" -m app.mcp_server
popd
