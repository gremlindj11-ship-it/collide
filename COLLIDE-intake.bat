@echo off
rem Optional: check files now without opening the app. Drag a file or folder onto this, or run it for the Incoming folder.
cd /d "%~dp0"
python -m collide intake %*
python -m collide status
pause
