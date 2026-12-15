@echo off
rem ---------------------------------------------------------------
rem  wow_queue_alert launcher (stdlib-only script, no pip deps).
rem  Finds a REAL Python 3 runtime and starts the script with pythonw.
rem  The 0-byte python.exe stub in WindowsApps (Microsoft Store alias)
rem  is skipped on purpose - it never runs the script.
rem ---------------------------------------------------------------
setlocal
cd /d "%~dp0"
set "SCRIPT=%~dp0wow_queue_alert.py"
set "PYW="

rem 1) portable runtime shipped next to this script
if exist "%~dp0runtime\pythonw.exe" set "PYW=%~dp0runtime\pythonw.exe"
if not defined PYW if exist "%~dp0python\pythonw.exe" set "PYW=%~dp0python\pythonw.exe"

rem 2) pythonw.exe on PATH, excluding the Microsoft Store stub
if not defined PYW for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do (
    if not defined PYW (
        echo "%%~fP" | findstr /i /c:"\WindowsApps\" >nul || set "PYW=%%~fP"
    )
)

rem 3) common install locations
if not defined PYW for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if not defined PYW if exist "%%~fD\pythonw.exe" set "PYW=%%~fD\pythonw.exe"
)
if not defined PYW for /d %%D in ("%ProgramFiles%\Python3*") do (
    if not defined PYW if exist "%%~fD\pythonw.exe" set "PYW=%%~fD\pythonw.exe"
)
rem bundled runtime of WorkBuddy on this machine
if not defined PYW for /d %%D in ("%USERPROFILE%\.workbuddy\binaries\python\versions\3.*") do (
    if not defined PYW if exist "%%~fD\pythonw.exe" set "PYW=%%~fD\pythonw.exe"
)

if not defined PYW (
    echo [wow_queue_alert] No usable Python 3 runtime found.
    echo Install Python 3, or put a portable runtime at "%~dp0runtime\pythonw.exe".
    pause
    exit /b 1
)

rem debug / console mode: run attached so output stays in this window
if defined WQA_DEBUG goto :debug

start "" "%PYW%" "%SCRIPT%" %*
exit /b 0

:debug
set "PY=%PYW:pythonw.exe=python.exe%"
"%PY%" "%SCRIPT%" %*
pause
exit /b %errorlevel%
