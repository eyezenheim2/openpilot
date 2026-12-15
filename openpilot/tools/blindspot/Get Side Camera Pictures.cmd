@echo off
rem Double-click: copies the side camera's new pictures from the comma into Documents\Side Camera
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_side_pictures.ps1"
