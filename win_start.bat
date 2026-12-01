@echo off
REM FH DualSense - Windows launcher (zuv).
REM Bundle lives in app/. Auto-downloads from GitHub Releases if missing.
REM Set PRERELEASE=true to follow prereleases (rolling v999.0.0 release) instead of stable releases.
setlocal EnableDelayedExpansion

set "PRERELEASE=false"

set "DIR=%~dp0"
set "APP=%DIR%app"
set "BUNDLE=%APP%\fhds.zuv.py"
set "REPO=HamzaYslmn/Forza-Horizon-DualSense-Python"

if /i "%PRERELEASE%"=="true" (
    set "URL=https://github.com/%REPO%/releases/download/v999.0.0/fhds.zuv.py"
) else (
    set "URL=https://github.com/%REPO%/releases/latest/download/fhds.zuv.py"
)
set "FLAGS="

REM Steam wrapper: the game command starts at the first argument that is a path or URL
REM (contains \ or /) and runs to the end. Everything before it goes to the app,
REM including flag values such as --port 5301 (cmd also splits --port=5301 at "=").
set "GAME="
:argloop
if "%~1"=="" goto ready
set "a=%~1"

if defined GAME goto append_game
if not "!a:\=!"=="!a!" goto start_game
if not "!a:/=!"=="!a!" goto start_game
set "FLAGS=!FLAGS! %1"
goto next_arg
:start_game
set "GAME=%1"
goto next_arg
:append_game
set "GAME=!GAME! %1"
:next_arg

shift
goto argloop

:ready
if not exist "%APP%" mkdir "%APP%"

if not exist "%BUNDLE%" (
    echo Downloading fhds.zuv.py...
    curl.exe -L --fail -o "%BUNDLE%" "%URL%" || (
        echo Download failed. Get it manually from https://github.com/%REPO%/releases
        pause & exit /b 1
    )
)

where uv >nul 2>nul
if errorlevel 1 (
    echo Installing uv...
    powershell -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    where uv >nul 2>nul || (echo uv not on PATH - restart terminal. & pause & exit /b 1)
)

REM Optional Steam wrapper: pass game cmd (e.g. start "" steam://rungameid/1551360)
if defined GAME start "" %GAME%

REM Don't let host Python env leak into the bundled venv.
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
REM Force uv to use its own managed Python (python-build-standalone) instead
set "UV_PYTHON_PREFERENCE=only-managed"


uv run "%BUNDLE%" %FLAGS%
endlocal
exit /b %ERRORLEVEL%