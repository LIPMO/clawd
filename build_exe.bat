@echo off
rem Construit dist\Clawd.exe (un seul fichier, sans console) avec PyInstaller.
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% -m pip install --upgrade pyinstaller psutil pillow || goto :err
%PY% -m PyInstaller --noconfirm --onefile --noconsole --name Clawd --icon NONE --add-data "web;web" run_clawd.py || goto :err
echo.
echo OK : dist\Clawd.exe est pret. Au premier lancement il cree config.json a cote de lui.
pause
exit /b 0
:err
echo La construction a echoue.
pause
exit /b 1
