@echo off
cd /d "%~dp0.."
call "%~dp0_python.cmd"
"%PY%" cluster.py fusion oui
echo Pour l appliquer tout de suite : reprendre-amd.cmd puis preter-amd.cmd
timeout /t 8
