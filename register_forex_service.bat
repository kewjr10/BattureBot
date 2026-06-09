@echo off
REM ============================================================================
REM register_forex_service.bat — install forex_bot.py as the BattureBot-Forex
REM NSSM Windows service. Mirrors services\install_services.ps1 settings.
REM
REM Run from an ELEVATED (Administrator) command prompt:
REM   cd C:\Users\kewjr\BattureBot
REM   register_forex_service.bat
REM
REM BattureBot-Forex is a 24/5 daemon that manages its own FX-week schedule
REM internally, so it ALWAYS restarts on exit (AppExit Default Restart). The
REM poison pill exits with code 1, which triggers a clean NSSM reload.
REM ============================================================================
setlocal

set "SVC=BattureBot-Forex"
set "BATTURE_DIR=C:\Users\kewjr\BattureBot"
set "SCRIPT=%BATTURE_DIR%\forex_bot.py"
set "LOGFILE=%BATTURE_DIR%\logs\service_forex.log"

REM ── Locate NSSM (PATH, then common locations) ───────────────────────────────
set "NSSM="
for %%N in (nssm.exe) do if exist "%%~$PATH:N" set "NSSM=%%~$PATH:N"
if not defined NSSM if exist "%BATTURE_DIR%\tools\nssm.exe" set "NSSM=%BATTURE_DIR%\tools\nssm.exe"
if not defined NSSM if exist "C:\nssm\nssm.exe" set "NSSM=C:\nssm\nssm.exe"
if not defined NSSM if exist "C:\nssm\win64\nssm.exe" set "NSSM=C:\nssm\win64\nssm.exe"
if not defined NSSM (
    echo [FAIL] nssm.exe not found. Download from https://nssm.cc/download and
    echo        place it at %BATTURE_DIR%\tools\nssm.exe or on your PATH.
    exit /b 1
)
echo [OK] NSSM: %NSSM%

REM ── Locate Python ───────────────────────────────────────────────────────────
set "PYTHON="
for %%P in (python.exe) do if exist "%%~$PATH:P" set "PYTHON=%%~$PATH:P"
if not defined PYTHON set "PYTHON=C:\Users\kewjr\AppData\Local\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" (
    echo [FAIL] python.exe not found. Add Python to PATH or edit this script.
    exit /b 1
)
echo [OK] Python: %PYTHON%

if not exist "%BATTURE_DIR%\logs" mkdir "%BATTURE_DIR%\logs"

REM ── Remove existing service if present ──────────────────────────────────────
"%NSSM%" status %SVC% >nul 2>&1
if %ERRORLEVEL%==0 (
    echo [WARN] %SVC% already exists — removing and reinstalling.
    "%NSSM%" stop %SVC% >nul 2>&1
    timeout /t 2 /nobreak >nul
    "%NSSM%" remove %SVC% confirm >nul 2>&1
)

REM ── Install ─────────────────────────────────────────────────────────────────
"%NSSM%" install %SVC% "%PYTHON%" "%SCRIPT%"
if not %ERRORLEVEL%==0 ( echo [FAIL] nssm install failed for %SVC% & exit /b 1 )

"%NSSM%" set %SVC% AppDirectory "%BATTURE_DIR%"
"%NSSM%" set %SVC% Description "BattureBot OANDA practice XAU/USD trend bot (forex_bot). 24/5 daemon; manages its own FX-week schedule."
"%NSSM%" set %SVC% Start SERVICE_AUTO_START
"%NSSM%" set %SVC% AppStdout "%LOGFILE%"
"%NSSM%" set %SVC% AppStderr "%LOGFILE%"
"%NSSM%" set %SVC% AppStdoutShareMode 1
"%NSSM%" set %SVC% AppRotateFiles 1
"%NSSM%" set %SVC% AppRotateBytes 52428800
"%NSSM%" set %SVC% AppRestartDelay 30000
"%NSSM%" set %SVC% AppThrottle 30000
REM 24/5 daemon — always restart, including clean exit.
"%NSSM%" set %SVC% AppExit Default Restart

echo [OK] %SVC% installed. Log: %LOGFILE%
"%NSSM%" start %SVC%
if %ERRORLEVEL%==0 ( echo [OK] %SVC% started. ) else ( echo [WARN] %SVC% did not start — check: nssm status %SVC% )

echo.
echo Manage:  nssm start %SVC%  ^|  nssm stop %SVC%  ^|  nssm restart %SVC%
echo Tail:    Get-Content %LOGFILE% -Wait -Tail 30
endlocal
