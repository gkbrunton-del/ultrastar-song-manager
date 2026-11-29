@echo off
rem Starts UltraStar Song Manager with its venv. Double-click for the GUI, or pass the
rem usual options:  run.bat song.mp3 --preview   /   run.bat --edit chart.txt
setlocal
cd /d "%~dp0"
set "VENV=C:\Users\Gordon\venv"
if not exist "%VENV%\Scripts\python.exe" (
  echo Can't find the Python venv at %VENV%
  echo Create it as described in HANDOFF.md, or change VENV in run.bat.
  pause
  exit /b 1
)
call "%VENV%\Scripts\activate.bat"
python ultrastar_song_manager.py %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo UltraStar Song Manager stopped with an error ^(exit code %RC%^).
  pause
)
exit /b %RC%
