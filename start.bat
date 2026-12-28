@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Reel desk
set PY=python
where py >nul 2>nul && set PY=py -3
if not exist .venv\Scripts\python.exe (
  echo Setting up. This happens once and takes a few minutes.
  %PY% -m venv .venv || goto nopython
)
fc /b requirements.txt .venv\ready >nul 2>nul || (
  echo Installing what the app needs. This takes a few minutes.
  .venv\Scripts\python -m pip install -q -r requirements.txt || goto failed
  copy /y requirements.txt .venv\ready >nul
)
.venv\Scripts\python app.py
pause
exit /b
:nopython
echo Python 3.10 or newer is needed. Get it from python.org and tick "Add to PATH".
pause
exit /b 1
:failed
echo Setup did not finish. Check your internet connection and run this again.
pause
exit /b 1
