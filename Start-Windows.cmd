@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
where py >nul 2>nul
if errorlevel 1 goto python_fallback
py -3 -X utf8 scripts\bootstrap.py
goto finish
:python_fallback
python -X utf8 scripts\bootstrap.py
:finish
set "RESULT=%ERRORLEVEL%"
popd
if not "%RESULT%"=="0" echo Setup failed. Check Python 3.11+ and the messages above.
if /I not "%~1"=="--no-pause" pause
exit /b %RESULT%
