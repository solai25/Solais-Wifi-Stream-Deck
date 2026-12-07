@echo off
cd /d "%~dp0"
if not exist .venv ( py -3 -m venv .venv || goto :err )
call .venv\Scripts\activate.bat
if not exist .venv\.deps_ok (
  for %%p in (segno miniaudio pystray pillow) do pip install -q %%p
  echo ok> .venv\.deps_ok
)
start "" pythonw app.py
exit /b 0
:err
echo Python 3.9+ was not found. Install it from python.org (tick "Add to PATH") and retry.
pause
