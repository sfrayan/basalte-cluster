@echo off
cd /d "%~dp0.."
call "%~dp0_python.cmd"
"%PY%" cluster.py reprendre
timeout /t 5
