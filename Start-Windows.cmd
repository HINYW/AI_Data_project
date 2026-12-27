@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
rem Probe the launcher and real interpreters in PATH, skipping Store aliases.
for %%N in (py.exe python.exe python3.exe) do (
    for /f "delims=" %%P in ('where "$PATH:%%N" 2^>nul ^| findstr /i /v /l /c:"\WindowsApps"') do (
        set "PYTHON_EXE=%%P"
        if /i "%%N"=="py.exe" (
            "%%P" -3 -I -B -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
            if not errorlevel 1 goto launcher
        ) else (
            "%%P" -I -B -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
            if not errorlevel 1 goto interpreter
        )
    )
)
echo Python 3.11+ not found in PATH. Check Python installation and Windows app aliases.
set "RESULT=1"
goto done
:launcher
"%PYTHON_EXE%" -3 -X utf8 scripts\bootstrap.py
goto finish
:interpreter
"%PYTHON_EXE%" -X utf8 scripts\bootstrap.py
:finish
set "RESULT=%ERRORLEVEL%"
:done
popd
if not "%RESULT%"=="0" echo Setup failed. Check Python 3.11+ and the messages above.
if /I not "%~1"=="--no-pause" pause
exit /b %RESULT%
