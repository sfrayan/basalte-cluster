@echo off
cd /d "%~dp0.."
call "%~dp0_python.cmd"
"%PY%" cluster.py code-distant
pause
