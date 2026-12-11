@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo.
if exist ".local-models\sam2.1_hiera_tiny.pt" (
  echo Open http://127.0.0.1:5070 in your browser.
  ".venv\Scripts\python.exe" app.py --local-model-dir ".local-models"
  if errorlevel 1 goto failed
  exit /b 0
)
echo After entering credentials, open http://127.0.0.1:5070 in your browser.
".venv\Scripts\python.exe" app.py --connect
if not errorlevel 1 exit /b 0
:failed
echo.
echo Setup could not finish. Check the error above and the README.
pause
exit /b 1
