@echo off
rem Optional, once: makes the cable unnecessary from then on. Plug the Thor into this PC with a USB cable, with
rem USB debugging switched on (Settings > About > tap Build number 7 times, then Settings > System > Developer options).
rem It installs the small Thor Hub helper and switches on Wireless debugging, which the helper keeps on after restarts.
setlocal
set "ROOT=%~dp0"
if not exist "%ROOT%.venv\Scripts\python.exe" (
  echo Open Thor Hub.exe first: it sets up what this needs.
  pause
  exit /b 1
)
set "ADB=adb"
for /f "usebackq delims=" %%A in (`call "%ROOT%.venv\Scripts\python.exe" "%ROOT%hub\thor_link.py" adb`) do set "ADB=%%A"

echo Waiting for the Thor on USB. If it asks whether to allow this PC, tick "Always allow" and tap Allow.
"%ADB%" wait-for-usb-device >nul 2>nul
"%ROOT%.venv\Scripts\python.exe" "%ROOT%hub\thor_link.py" setup || (pause & exit /b 1)
echo.
echo From now on, open Thor Hub.exe and it finds the Thor over Wi-Fi.
pause
