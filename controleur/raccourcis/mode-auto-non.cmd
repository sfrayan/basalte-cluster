@echo off
cd /d "%~dp0.."
call "%~dp0_python.cmd"
"%PY%" cluster.py auto non
timeout /t 5
