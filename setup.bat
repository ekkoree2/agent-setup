@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "py=python"
%py% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if not errorlevel 1 goto run
set "py=%LocalAppData%\Programs\Python\Python313\python.exe"
if exist "%py%" goto run
if "%~1"=="preview" (
    echo python is missing, setup.bat will install it
    goto stop
)
echo installing python, this takes a minute
curl -fsSL -o "%TEMP%\python-setup.exe" https://www.python.org/ftp/python/3.13.16/python-3.13.16-amd64.exe
if errorlevel 1 goto missing
start /wait "" "%TEMP%\python-setup.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0
if exist "%py%" goto run
:missing
echo python was not installed, get it from https://www.python.org/downloads/ and run this file again
:stop
pause
exit /b 1
:run
"%py%" -B main.py %*
set "code=%errorlevel%"
if not "%code%"=="0" goto pause_exit
if "%~1"=="" exit /b 0
if /i "%~1"=="menu" exit /b 0
:pause_exit
pause
exit /b %code%
