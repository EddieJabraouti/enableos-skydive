@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" uv sync || (pause & exit /b 1)
if not exist "%LOCALAPPDATA%\EnableOS\models\silero_vad.onnx" .venv\Scripts\python.exe -c "from enableos import models; models.ensure()" || (pause & exit /b 1)
start "" ".venv\Scripts\pythonw.exe" -m enableos
