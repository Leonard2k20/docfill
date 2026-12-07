@echo off
setlocal
cd /d "%~dp0"
title DocFill - build the Windows app
echo.
echo  DocFill - build the Windows app (DocFill.exe)
echo  =============================================
echo.
if not exist .venv\Scripts\python.exe (
  echo DocFill is not installed yet. Run install.bat first.
  pause
  exit /b 1
)
for /f "delims=" %%V in ('.venv\Scripts\python.exe -c "from docfill.config import VERSION; print(VERSION)"') do set "VER=%%V"
echo Version %VER%
echo.
rem ---- automatic updates: the app looks for new versions on your GitHub page (asked once)
if exist docfill\update_repo.txt goto :haverepo
echo  AUTOMATIC UPDATES
echo  The app can update itself from a free GitHub page of yours: github.com/YOURNAME/docfill-updates
echo  Type your GitHub user name and press Enter. Just press Enter to build without updates.
echo.
set "GHUSER="
set /p "GHUSER=GitHub user name: "
if not defined GHUSER goto :norepo
>docfill\update_repo.txt echo %GHUSER%/docfill-updates
:haverepo
set /p REPO=<docfill\update_repo.txt
echo Updates come from: github.com/%REPO%
echo.
:norepo
echo [1/3] Installing the free build tool PyInstaller ...
.venv\Scripts\python.exe -m pip install --upgrade pyinstaller >nul
if errorlevel 1 (
  echo Could not install PyInstaller. Check the internet connection.
  pause
  exit /b 1
)
echo [2/3] Building DocFill.exe - this takes 2 to 5 minutes ...
.venv\Scripts\python.exe -m PyInstaller packaging\docfill.spec --noconfirm --distpath dist --workpath build\pyinstaller --log-level WARN
if errorlevel 1 (
  echo.
  echo The build failed. Send the text above to support.
  pause
  exit /b 1
)
echo [3/3] Creating the files to share ...
if exist "dist\DocFill-%VER%-portable.zip" del "dist\DocFill-%VER%-portable.zip"
powershell -NoProfile -Command "Compress-Archive -Path 'dist\DocFill' -DestinationPath 'dist\DocFill-%VER%-portable.zip'"
set "ISCC="
for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
  if exist %%P set "ISCC=%%~P"
)
if defined ISCC (
  "%ISCC%" /Qp /DMyAppVersion=%VER% packaging\installer.iss
  if not errorlevel 1 echo   Installer : dist\DocFill-%VER%-Setup.exe
) else (
  echo   Tip: install the free "Inno Setup 6" from https://jrsoftware.org/isdl.php
  echo        and run build_app.bat again to also get a normal installer DocFill-Setup.exe.
)
echo.
echo Done.
if defined REPO if exist "dist\DocFill-%VER%-Setup.exe" (
  echo.
  echo  TO PUBLISH THIS VERSION: the GitHub page opens now.
  echo  Drag dist\DocFill-%VER%-Setup.exe into it and click "Publish release".
  echo  Every installed DocFill then offers the update.
  start "" "https://github.com/%REPO%/releases/new?tag=v%VER%&title=DocFill%%20%VER%"
)
echo   App       : dist\DocFill\DocFill.exe   (double-click to start)
echo   To share  : dist\DocFill-%VER%-portable.zip   (unzip anywhere, start DocFill.exe)
echo.
explorer dist
pause
