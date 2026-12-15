@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Setting up FloatChat with Python 3.11...
  py -3.11 -m venv .venv
  if errorlevel 1 goto failed
  .venv\Scripts\python.exe -m pip install -r requirements-lock.txt
  if errorlevel 1 goto failed
)
if not exist "data\argo.sqlite3" (
  echo Downloading and ingesting initial Argo permanent collection...
  .venv\Scripts\python.exe -m app.cli seed
  if errorlevel 1 goto failed
)
echo FloatChat will be available at http://127.0.0.1:8000
echo Keep this window open. Press Ctrl+C to stop.
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
if errorlevel 1 goto failed
exit /b 0
:failed
echo FloatChat could not start. Read the error above and README.md.
pause
exit /b 1
