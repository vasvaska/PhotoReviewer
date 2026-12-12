@echo off
setlocal
cd /d "%~dp0"
if exist "dist\PhotoReview\PhotoReview.exe" (
    "dist\PhotoReview\PhotoReview.exe"
) else (
    python -m photoreview
)
if errorlevel 1 pause
