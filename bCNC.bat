@echo off
set DIR=%~dp0
set DIR=%DIR%bCNC\
set PYTHONPATH=%DIR%lib;%PYTHONPATH%
cd %~dp0
start python -m bCNC
