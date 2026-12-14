@echo off
rem Lance Clawd dans une console (Ctrl+C pour arreter).
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% --version >nul 2>nul || (
  echo Python est introuvable. Installe-le avec : winget install Python.Python.3.12
  echo ou depuis https://www.python.org/downloads/ ^(coche "Add python.exe to PATH"^).
  pause
  exit /b 1
)
%PY% run_clawd.py %*
pause
