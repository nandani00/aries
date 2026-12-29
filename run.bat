@echo off
cd /d "%~dp0"
set "OLLAMA_MODELS=D:\Ollama\models"

REM Start Ollama automatically if not already listening on port 11434
tasklist /FI "IMAGENAME eq ollama.exe" 2>NUL | find /I "ollama.exe" >NUL
if errorlevel 1 (
    if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
        start "Ollama Server" /MIN "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" serve
        timeout /t 2 /nobreak >NUL
    )
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" main.py
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py
) else (
    echo Virtual environment not found. Run: python -m venv .venv ^&^& .venv\Scripts\python -m pip install -r requirements.txt
    pause
)
