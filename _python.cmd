@echo off
set "PY=%APPDATA%\uv\python\cpython-3.12-windows-x86_64-none\python.exe"
if not exist "%PY%" set "PY=python"
