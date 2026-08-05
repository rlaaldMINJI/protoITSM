@echo off
setlocal
cd /d "%~dp0\.."
set QDRANT__STORAGE__STORAGE_PATH=%CD%\qdrant_storage
if not exist "%QDRANT__STORAGE__STORAGE_PATH%" mkdir "%QDRANT__STORAGE__STORAGE_PATH%"
echo Starting Qdrant server...
echo Dashboard: http://127.0.0.1:6333/dashboard
echo Storage: %QDRANT__STORAGE__STORAGE_PATH%
cd /d "%~dp0..\tools\qdrant"
qdrant.exe
