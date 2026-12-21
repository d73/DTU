@echo off
if /I "%~1"=="--root" (
    "%~dp0daemon.exe" --root "%~2" inspect %3 %4
) else (
    "%~dp0daemon.exe" inspect %*
)
