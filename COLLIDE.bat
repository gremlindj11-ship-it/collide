@echo off
rem COLLIDE 0.11 - the one launcher. Double-click it, or the COLLIDE shortcut on your desktop.
setlocal
cd /d "%~dp0"
title COLLIDE
python --version >nul 2>&1
if errorlevel 1 goto nopython
python -c "import mutagen, numpy" >nul 2>&1
if errorlevel 1 goto install
:deps_ok
python -c "import pyrekordbox" >nul 2>&1
if errorlevel 1 goto rekordbox
:rb_ok
python -c "import onnxruntime" >nul 2>&1
if errorlevel 1 goto styles
:st_ok
where ffmpeg >nul 2>&1
if errorlevel 1 echo FFmpeg was not found. COLLIDE will open, but no file can be verified until FFmpeg is on your PATH.
rem The COLLIDE desktop shortcut always points at this version (made or updated here). It starts this window minimised.
powershell -NoProfile -NonInteractive -Command "$d=[Environment]::GetFolderPath('Desktop'); $l=Join-Path $d 'COLLIDE.lnk'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut($l); if ($s.TargetPath -ne '%~f0') { $s.TargetPath='%~f0'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7; $s.Description='COLLIDE'; $s.Save(); Write-Output ('Desktop shortcut now opens: %~f0') }"
rem First run: copy the data of COLLIDE 0.6 if it sits next to this folder. Copies only; safe to repeat.
if exist "..\COLLIDE-0.6\collide\collide.db" python -m collide adopt "..\COLLIDE-0.6\collide"
echo Starting COLLIDE. This window can stay minimised; closing it closes COLLIDE.
python -m collide ui
if errorlevel 1 pause
exit /b 0
:install
echo First run: installing the two small packages COLLIDE needs - mutagen and numpy.
python -m pip install --user -r requirements.txt
if errorlevel 1 goto failed
goto deps_ok
:rekordbox
echo Installing the optional Rekordbox reader - pyrekordbox. If this fails COLLIDE still works, without reading Rekordbox.
python -m pip install --user -r requirements-rekordbox.txt
goto rb_ok
:styles
echo Installing the optional style listener - onnxruntime (Microsoft, MIT licence). If this fails COLLIDE still works, without sound similarity.
python -m pip install --user -r requirements-styles.txt
goto st_ok
:nopython
echo Python is not installed or not on your PATH. Install it from python.org and tick "Add python.exe to PATH".
:failed
pause
exit /b 1
