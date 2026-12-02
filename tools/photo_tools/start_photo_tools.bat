@echo off
rem Opens Photo Tools (studio poster photos, templates, frame corners). No console window.
cd /d "%~dp0..\.."
start "" "tools\venv\Scripts\pythonw.exe" "tools\photo_tools\photo_tools.py"
