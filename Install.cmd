@echo off
setlocal
echo Usage Meter for Windows
echo If Usage Meter is running, quit it before updating.
py -3.13 -I -c "pass" >nul 2>&1
if not errorlevel 1 (
    py -3.13 -I "%~dp0install.py" %*
    goto done
)
py -3.12 -I -c "pass" >nul 2>&1
if not errorlevel 1 (
    py -3.12 -I "%~dp0install.py" %*
    goto done
)
python -I -c "pass" >nul 2>&1
if errorlevel 1 (
    echo Install 64-bit Python 3.12 or 3.13 from https://www.python.org/downloads/windows/
    pause
    exit /b 1
)
python -I "%~dp0install.py" %*
:done
set "result=%errorlevel%"
if not "%result%"=="0" echo Installation failed. See the error above.
if "%~1"=="" pause
exit /b %result%
