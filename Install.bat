@echo off
rem Sets up (or repairs/updates) UltraStar Song Manager's Python and libraries in
rem this folder.  Options: Install.bat -Torch cpu  (no NVIDIA card use)  /  -Torch gpu
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\install.ps1" %*
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
