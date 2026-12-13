@echo off
setlocal
rem One-click start for the OpenF1 -> ATLAS bridge. Run it after every reboot.
rem   1. Docker Desktop + containers (Kafka, Stream API, Key Generator, Kafka UI)
rem   2. Python virtual environment + dependencies (first run only)
rem   3. Web UI on http://localhost:8888

rem run from the repo root even when double-clicked
pushd "%~dp0.."

echo ========================================
echo   OpenF1 -^> ATLAS Bridge - Starting Up
echo ========================================
echo.

echo [1/3] Docker...
set tries=0
docker info >nul 2>&1
if not errorlevel 1 goto dockerup
echo       Docker Desktop is not running - starting it...
start "" "C:\Program Files\Docker\Docker\Docker Desktop.exe"
:waitdocker
timeout /t 5 /nobreak >nul
set /a tries+=1
docker info >nul 2>&1
if not errorlevel 1 goto dockerup
if %tries% GEQ 36 goto dockerfail
goto waitdocker
:dockerfail
echo ERROR: Docker Desktop did not start within 3 minutes.
pause
exit /b 1
:dockerup
docker compose up -d --wait
if errorlevel 1 (
    echo ERROR: Docker containers failed to start - see the messages above.
    pause
    exit /b 1
)
echo       Kafka, Stream API and Key Generator are healthy.
echo.

echo [2/3] Python environment...
if not exist ".venv\Scripts\python.exe" (
    echo       Creating .venv ^(first run^)...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Could not create a virtual environment. Install Python 3.11+ from python.org.
        pause
        exit /b 1
    )
)
".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt --quiet --disable-pip-version-check
if errorlevel 1 (
    echo ERROR: Failed to install Python dependencies.
    pause
    exit /b 1
)
echo       Dependencies installed.
echo.

echo [3/3] Starting the bridge web UI...
echo.
echo ========================================
echo   Open http://localhost:8888
echo   In ATLAS: broker 127.0.0.1:29092
echo   Keep this window open. Ctrl+C stops it.
echo ========================================
echo.
start "" http://localhost:8888
cd backend
"..\.venv\Scripts\python.exe" server.py

echo.
echo Web UI stopped. Docker containers keep running ^(docker compose down to stop them^).
popd
pause
