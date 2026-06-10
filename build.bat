@echo off
setlocal

echo.
echo  ╔══════════════════════════════════════════╗
echo  ║   Personal Intelligence Dashboard        ║
echo  ║   Build ^& Deploy                         ║
echo  ╚══════════════════════════════════════════╝
echo.

:: ── Check Docker is running ───────────────────────────────────────────────────
echo [1/5] Checking Docker...
docker info >nul 2>&1
if errorlevel 1 (
    echo.
    echo  ERROR: Docker is not running.
    echo  Open Docker Desktop and wait for "Engine running", then re-run this script.
    echo.
    pause
    exit /b 1
)
echo        Docker OK

:: ── Check .env exists ─────────────────────────────────────────────────────────
echo [2/5] Checking .env...
if not exist ".env" (
    echo        No .env found — copying from .env.example...
    copy ".env.example" ".env" >nul

    :: Generate random Infisical secrets
    for /f "delims=" %%i in ('powershell -Command "-join ((65..90)+(97..122)+(48..57) | Get-Random -Count 32 | %%{[char]$_})"') do set ENC_KEY=%%i
    for /f "delims=" %%i in ('powershell -Command "-join ((65..90)+(97..122)+(48..57) | Get-Random -Count 32 | %%{[char]$_})"') do set AUTH_KEY=%%i

    echo. >> .env
    echo # === Infisical Generated Secrets =================================== >> .env
    echo INFISICAL_ENCRYPTION_KEY=%ENC_KEY% >> .env
    echo INFISICAL_AUTH_SECRET=%AUTH_KEY% >> .env

    echo        .env created with generated Infisical secrets
    echo.
    echo  *** ACTION REQUIRED ***
    echo  Open .env and fill in ROBINHOOD_USERNAME / PASSWORD if you want
    echo  the worker to start without using the admin UI.
    echo  (You can also enter creds via http://localhost:8000/admin after startup)
    echo.
) else (
    echo        .env found
)

:: ── Switch Docker to default context ──────────────────────────────────────────
docker context use default >nul 2>&1

:: ── Build containers ──────────────────────────────────────────────────────────
echo [3/5] Building containers (this takes a minute first time)...
docker compose up --build -d
if errorlevel 1 (
    echo.
    echo  ERROR: docker compose failed. Check output above.
    pause
    exit /b 1
)
echo        Containers started

:: ── Ollama model init ─────────────────────────────────────────────────────────
echo [4/5] Ollama model init (ollama-init container handles this automatically)...
echo        Models download in the background — dashboard loads immediately.
echo        Track progress: docker compose logs -f ollama-init
echo        Models needed: phi3:mini (~2.3 GB) + gemma2:2b (~1.6 GB) + phi3-briefing (custom)

:: ── Health check ──────────────────────────────────────────────────────────────
echo [5/5] Waiting for API to be ready...
set /a attempts=0
:healthloop
set /a attempts+=1
if %attempts% gtr 20 (
    echo        WARNING: API did not respond after 20 attempts — check logs below
    goto :done
)
powershell -Command "try { $r = Invoke-WebRequest -Uri http://localhost:8000/health -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if errorlevel 1 (
    powershell -Command "Start-Sleep -Milliseconds 1500" >nul
    goto :healthloop
)
echo        API is up

:done
echo.
echo  ╔══════════════════════════════════════════╗
echo  ║   All done!                              ║
echo  ╚══════════════════════════════════════════╝
echo.
echo  Dashboard:   http://localhost:8000
echo  Admin:       http://localhost:8000/admin
echo  Mobile:      http://localhost:8000/mobile
echo  API Docs:    http://localhost:8000/docs
echo  Vault UI:    http://localhost:8080
echo.
echo  GPU acceleration (optional, requires NVIDIA + nvidia-container-toolkit):
echo    docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
echo.
echo  Useful commands:
echo    docker compose logs -f ollama-init    (AI model download progress)
echo    docker compose logs -f workers        (data pollers)
echo    docker compose logs -f api            (API server)
echo    docker compose down                   (stop everything)
echo    build.bat                             (rebuild after code changes)
echo.
pause
