@echo off
REM Double-click to install the CAS Community SimHub plugin + dashboards. Close SimHub first.
REM Elevates so the plugin DLL can be copied into the SimHub program folder.
set "PS=%~dp0Install-CAS.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%PS%'"
