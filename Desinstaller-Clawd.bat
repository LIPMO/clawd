@echo off
rem Desinstalle Clawd (tache planifiee + regle de pare-feu). Les fichiers restent en place.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\uninstall.ps1"
