@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PORT=%REEL_PORT%
if "%PORT%"=="" set PORT=18917
echo Stopping Reel desk...
rem the window start.bat opened, with the app inside it
taskkill /fi "WINDOWTITLE eq Reel desk*" /t /f >nul 2>nul
rem and anything still holding the port (for example an app started another way)
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":%PORT% .*LISTENING"') do taskkill /pid %%p /t /f >nul 2>nul
timeout /t 2 /nobreak >nul
echo Starting Reel desk...
start "Reel desk" "%~dp0start.bat"
exit /b
