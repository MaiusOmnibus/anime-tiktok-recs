@echo off
title Clipper
rem A newer PowerShell leaves a setting that hides the commands of Windows PowerShell.
set "PSModulePath="
if not exist "%~dp0deploy\windows\clipper.ps1" (
  echo Please extract the whole ZIP file first: right-click it and choose "Extract All".
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\windows\clipper.ps1" %*
if errorlevel 1 (
  echo.
  echo Clipper stopped because of a problem. The lines above say what happened.
  if not defined CI pause
  exit /b 1
)
