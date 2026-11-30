@echo off
rem Starts UltraStar Song Manager.  Double-click for the app, or pass the usual
rem options:  run.bat song.mp3 --preview   /   run.bat --edit chart.txt
rem Uses the app's own .venv (made by Install.bat); else the venv named by
rem USM_VENV, else %USERPROFILE%\venv (a hand-made developer venv).
setlocal
cd /d "%~dp0"
set "VENV=%~dp0.venv"
if not exist "%VENV%\Scripts\python.exe" if defined USM_VENV set "VENV=%USM_VENV%"
if not exist "%VENV%\Scripts\python.exe" set "VENV=%USERPROFILE%\venv"
if not exist "%VENV%\Scripts\python.exe" (
  echo UltraStar Song Manager isn't set up yet: its Python libraries are missing.
  echo Double-click Install.bat in this folder ^(or run the Setup program again^).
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
