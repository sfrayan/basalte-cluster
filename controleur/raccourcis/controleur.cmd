@echo off
title Basalte - controleur du cluster
cd /d "%~dp0.."
call "%~dp0_python.cmd"
"%PY%" cluster.py
pause
