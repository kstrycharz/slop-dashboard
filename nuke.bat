@echo off
echo.
echo  WARNING: This will delete ALL persistent data:
echo    - Robinhood credentials
echo    - ESPP config
echo    - Robinhood session token
echo    - Ollama AI models
echo    - All cached portfolio/news data
echo.
set /p CONFIRM="Type YES to confirm: "
if /i not "%CONFIRM%"=="YES" (
    echo Cancelled.
    exit /b 0
)

echo.
echo Stopping containers and deleting volumes...
cd /d "%~dp0"
docker compose down -v --remove-orphans

echo.
echo Done. All persistent data deleted.
echo Run build.bat to start fresh.
echo.
pause
