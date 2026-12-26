@echo off
cd /d "%~dp0"
python -m PyInstaller --noconfirm --onedir --windowed --name CatCursorSmooth ^
  --distpath "release26" --workpath "build_tmp" ^
  --hidden-import win32_cursor --hidden-import orjson --hidden-import game_detect ^
  --version-file "version_info.txt" ^
  host.py ^
  --add-data "cat.js;." ^
  --add-data "coats.js;." ^
  --add-data "yarn.js;." ^
  --add-data "driver.js;." ^
  --add-data "smooth.js;." ^
  --add-data "node_bridge.js;." ^
  --add-data "app.ico;."
if errorlevel 1 exit /b 1
for /f "delims=" %%i in ('where node') do (
  copy /Y "%%i" "release26\CatCursorSmooth\_internal\node.exe" >nul
  goto :copied
)
:copied
echo BUILD_OK
