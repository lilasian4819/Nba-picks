@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto run
echo First run: setting up. This takes a few minutes.
set PY=python
where py >nul 2>nul
if not errorlevel 1 set PY=py
%PY% -m venv .venv
if errorlevel 1 goto nopython
.venv\Scripts\python.exe -m pip install -q -r requirements.txt
if errorlevel 1 goto failed
:run
.venv\Scripts\python.exe -m nba today
pause
exit /b
:nopython
echo Python was not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
pause
exit /b
:failed
rmdir /s /q .venv
echo Setup failed. Check your internet connection and try again.
pause
