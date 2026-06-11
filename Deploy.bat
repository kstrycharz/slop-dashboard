@echo off
title Intelligence Dashboard - Deploy to Production
cd /d "%~dp0"

echo Committing local changes...
git add -A
git commit -m "deploy: %date% %time%"

echo Pushing to 192.168.1.200 - the server rebuilds and restarts automatically...
git push production main
if errorlevel 1 (
    echo.
    echo   DEPLOY FAILED - see errors above.
) else (
    echo.
    echo   Deployed. Live at http://192.168.1.200:8000
)
echo.
pause
