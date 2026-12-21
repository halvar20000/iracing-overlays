@echo off
REM Double-click to install the CAS Community SimHub plugin + dashboards. Close SimHub first.
REM Elevates so the plugin DLL can be copied into the SimHub program folder.
setlocal
set "CASPS=%~dp0Install-CAS.ps1"
if exist "%CASPS%" goto run
echo.
echo   Install-CAS.ps1 wurde nicht gefunden.
echo   Die ZIP-Datei bitte zuerst ENTPACKEN: Rechtsklick auf die ZIP - "Alle extrahieren",
echo   dann "Install CAS Plugin.bat" im entpackten Ordner starten.
echo.
echo   Install-CAS.ps1 not found - extract the ZIP first, then run the .bat from that folder.
echo.
pause
exit /b 1
:run
REM the path goes in double quotes ([char]34): a folder with a space broke -File before
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File ' + [char]34 + $env:CASPS + [char]34)"
