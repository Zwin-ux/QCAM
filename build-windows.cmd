@echo off
setlocal
cd /d "%~dp0"
if not defined GODOT set "GODOT=godot"
"%GODOT%" --version | findstr /B /C:"4.8.stable" >nul
if errorlevel 1 (
  echo Set GODOT to the official Godot 4.8 stable console executable. Install its Windows export templates.
  exit /b 1
)
if not exist "build\windows" mkdir "build\windows"
"%GODOT%" --headless --path desktop --import || exit /b 1
"%GODOT%" --headless --path desktop --export-release "Windows Desktop" "%CD%\build\windows\QCAM.exe" || exit /b 1
if not exist "build\windows\QCAM.exe" exit /b 1
if not exist "build\windows\QCAM.pck" exit /b 1
copy /Y "LICENSE" "build\windows\LICENSE.txt" >nul || exit /b 1
copy /Y "docs\GODOT-LICENSE.txt" "build\windows\GODOT-LICENSE.txt" >nul || exit /b 1
copy /Y "docs\LUCIDE-LICENSE.txt" "build\windows\LUCIDE-LICENSE.txt" >nul || exit /b 1
if not exist "build\windows\examples\openpocket" mkdir "build\windows\examples\openpocket"
if not exist "build\windows\examples\rptu" mkdir "build\windows\examples\rptu"
for %%F in (NOTICE.md 7.step 9.step pin.qsweep) do (
  copy /Y "examples\rptu\%%F" "build\windows\examples\rptu\%%F" >nul || exit /b 1
)
if not exist "build\windows\scripts" mkdir "build\windows\scripts"
copy /Y "scripts\setup_geometry.py" "build\windows\scripts\setup_geometry.py" >nul || exit /b 1
copy /Y "examples\sensor-plate.step" "build\windows\examples\sensor-plate.step" >nul || exit /b 1
copy /Y "examples\clamp.qsweep" "build\windows\examples\clamp.qsweep" >nul || exit /b 1
copy /Y "examples\motion-library.json" "build\windows\examples\motion-library.json" >nul || exit /b 1
copy /Y "examples\assembly-review.json" "build\windows\examples\assembly-review.json" >nul || exit /b 1
copy /Y "examples\repeat-job.json" "build\windows\examples\repeat-job.json" >nul || exit /b 1
copy /Y "examples\camera-nest-mm.dxf" "build\windows\examples\camera-nest-mm.dxf" >nul || exit /b 1
if not exist "build\windows\fusion\QCAMExport" mkdir "build\windows\fusion\QCAMExport"
for %%F in (QCAMExport.manifest QCAMExport.py) do (
  copy /Y "fusion\QCAMExport\%%F" "build\windows\fusion\QCAMExport\%%F" >nul || exit /b 1
)
copy /Y "examples\bridge.step" "build\windows\examples\bridge.step" >nul || exit /b 1
copy /Y "examples\pocket-review.json" "build\windows\examples\pocket-review.json" >nul || exit /b 1
copy /Y "examples\library.json" "build\windows\examples\library.json" >nul || exit /b 1
for %%F in (NOTICE.md LICENSE.txt openpocket-shell.stl openpocket-shell.step) do (
  copy /Y "examples\openpocket\%%F" "build\windows\examples\openpocket\%%F" >nul || exit /b 1
)
echo QCAM built in build\windows. Keep the executable, pack, licenses and examples together.
