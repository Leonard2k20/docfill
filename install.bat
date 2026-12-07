@echo off
setlocal
cd /d "%~dp0"
title DocFill - installation
echo.
echo  DocFill - installation
echo  ======================
echo.
set "PY="
where py >nul 2>nul
if %errorlevel%==0 (
  for %%V in (3.13 3.12 3.11 3.10) do (
    if not defined PY (
      py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V"
    )
  )
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python was not found.
  echo Install Python 3.13 ^(Windows installer 64-bit^) from https://www.python.org/downloads/windows/
  echo and tick "Add python.exe to PATH" during the installation. Then run install.bat again.
  echo.
  pause
  exit /b 1
)
echo Using: %PY%
%PY% -c "import sys; assert sys.version_info >= (3, 10), 'Python 3.10 or newer is required'" || (pause & exit /b 1)

if not exist .venv\Scripts\python.exe (
  echo Creating private Python environment in .venv ...
  %PY% -m venv .venv || (echo Could not create the environment. & pause & exit /b 1)
)
echo Installing packages (needs internet once, about 250 MB) ...
.venv\Scripts\python.exe -m pip install --upgrade pip >nul
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Installing the packages failed. Check the internet connection and try again.
  pause
  exit /b 1
)
echo.
echo Checking the installation ...
.venv\Scripts\python.exe -c "from docfill.imaging import ocr; print('  Text recognition engines:', ', '.join(ocr.available_engines()) or 'none')"
.venv\Scripts\python.exe -c "from docfill.fonts import registry; registry.load(); print('  Fonts found:', len(registry.all()))"

echo Creating a desktop shortcut ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\DocFill.lnk'); $s.TargetPath='%~dp0start.bat'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7; $s.Description='DocFill - fill in scanned forms'; $s.Save()" >nul 2>nul

echo.
echo Done. Start DocFill with the "DocFill" shortcut on the desktop or with start.bat.
echo.
pause
