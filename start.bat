@echo off
rem Double-click to start. The first time it installs everything into this folder, which takes a while.
setlocal
cd /d "%~dp0"
title Transkrip Video/Audio
set PYTHONUTF8=1
set UV_CACHE_DIR=%~dp0.tools\cache
set UV_PYTHON_INSTALL_DIR=%~dp0.tools\python
set UV_PYTHON_PREFERENCE=only-managed

if exist .tools\uv.exe goto :ready
echo Menyiapkan app untuk pertama kali. Butuh internet dan beberapa menit.
rem Started from a newer PowerShell, the one of Windows would look for its commands in the wrong place.
set PSModulePath=
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\get-uv.ps1
if errorlevel 1 goto :failed

:ready
rem The NVIDIA libraries are large, so only computers with an NVIDIA card get them.
set GPU=
where nvidia-smi >nul 2>nul
if not errorlevel 1 set GPU=--extra gpu
.tools\uv.exe sync --frozen --no-dev %GPU%
if errorlevel 1 goto :failed
.venv\Scripts\python.exe -m video_transcript
if errorlevel 1 goto :failed
exit /b 0

:failed
echo.
echo App tidak bisa dibuka. Penyebabnya ada di tulisan di atas.
if not defined CI pause
exit /b 1
