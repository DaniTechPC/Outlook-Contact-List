@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
set "DEPS=%~dp0AllDependencies"
set "VENV=%DEPS%\venv"
set "VPY=%VENV%\Scripts\python.exe"
set "EXE=%ROOT%\Outlook Contact List.exe"

tasklist /FI "IMAGENAME eq Outlook Contact List.exe" | findstr /I /C:"Outlook Contact List.exe" >nul
if not errorlevel 1 (
    echo Close Outlook Contact List completely using More Options - Exit Program, then retry.
    goto :failed
)

if not exist "%DEPS%" mkdir "%DEPS%" || goto :failed
if not exist "%DEPS%\tmp" mkdir "%DEPS%\tmp" || goto :failed
set "TEMP=%DEPS%\tmp"
set "TMP=%DEPS%\tmp"
set "PIP_CACHE_DIR=%DEPS%\pip-cache"
set "PYINSTALLER_CONFIG_DIR=%DEPS%\pyinstaller-cache"
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPATH="
set "PYTHONHOME="

if exist "%VPY%" (
    "%VPY%" -c "import sys, tkinter; assert sys.version_info >= (3,11)" >nul 2>&1
    if not errorlevel 1 goto :install
    echo Existing build environment is invalid. Remove "%VENV%" and try again.
    goto :failed
)

echo [1/3] Creating isolated Python environment...
python -c "import sys, tkinter; assert sys.version_info >= (3,11)" >nul 2>&1
if not errorlevel 1 goto :python
py -3 -c "import sys, tkinter; assert sys.version_info >= (3,11)" >nul 2>&1
if not errorlevel 1 goto :py
 echo Python 3.11 or newer with Tkinter is required. Install it from python.org and retry.
 goto :failed
:python
python -m venv "%VENV%" || goto :failed
goto :install
:py
py -3 -m venv "%VENV%" || goto :failed

:install
echo [2/3] Installing dependencies into build\AllDependencies...
"%VPY%" -m pip install --upgrade pip || goto :failed
"%VPY%" -m pip install -r "%~dp0requirements.txt" || goto :failed
"%VPY%" "%ROOT%\code\BackEnd\python\backend_test.py" init || goto :failed

echo [3/3] Building Windows executable...
"%VPY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
 --name "Outlook Contact List" ^
 --icon "%ROOT%\code\FrontEnd\python\contacts.ico" ^
 --distpath "%DEPS%\dist" --workpath "%DEPS%\pyinstaller-work" --specpath "%DEPS%\spec" ^
 --paths "%ROOT%\code\BackEnd\python" ^
 --paths "%ROOT%\code\FrontEnd\python" ^
 --paths "%ROOT%\code\@ContactSyncing\python" ^
 --paths "%ROOT%\code\@CallForwarding\python" ^
 "%ROOT%\code\BackEnd\python\main.py" || goto :failed
if not exist "%DEPS%\dist\Outlook Contact List.exe" goto :failed
move /Y "%DEPS%\dist\Outlook Contact List.exe" "%EXE%" >nul || goto :failed
if not exist "%EXE%" goto :failed
 echo.
 echo BUILD SUCCESSFUL: "%EXE%"
 pause
 exit /b 0
:failed
 echo.
 echo BUILD FAILED. Review the error above. Any previous EXE is not a new build.
 pause
 exit /b 1
