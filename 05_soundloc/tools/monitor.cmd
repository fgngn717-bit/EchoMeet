@echo off
REM Serial monitor launcher. Bypasses the PowerShell execution policy.
REM Usage:  tools\monitor.cmd [COM6] [seconds] [-NoReset]
REM   1st arg = port (default COM6)
REM   2nd arg = capture seconds (default 0 = run forever)
REM   3rd arg = extra switches passed to monitor.ps1, e.g. -NoReset
setlocal
set PORT=%~1
if "%PORT%"=="" set PORT=COM6
set SECS=%~2
if "%SECS%"=="" set SECS=0
set EXTRA=%~3
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0monitor.ps1" -Port %PORT% -Seconds %SECS% %EXTRA%
endlocal
