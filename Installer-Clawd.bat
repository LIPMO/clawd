@echo off
rem Installe Clawd : demarrage automatique a louverture de session + pare-feu port 9090.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
