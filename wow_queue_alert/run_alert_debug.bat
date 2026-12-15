@echo off
rem Console/debug launcher: reuses the runtime detection in run_alert.bat
set "WQA_DEBUG=1"
call "%~dp0run_alert.bat" %*
