@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Voice Swap - Install ===

where py >nul 2>nul
if errorlevel 1 (
  echo Python 3.10 is not installed.
  echo Download it from: https://www.python.org/downloads/release/python-31011/
  echo IMPORTANT: tick "Add python.exe to PATH" during install, then run this file again.
  pause
  exit /b 1
)

py -3.10 -m venv venv
if errorlevel 1 (
  echo Python 3.10 is required. Install it from the link above.
  pause
  exit /b 1
)
call venv\Scripts\activate.bat
python -m pip install --upgrade pip

where nvidia-smi >nul 2>nul
if errorlevel 1 (
  echo No NVIDIA GPU found - installing CPU version ^(slower^).
  pip install torch==2.3.1 torchaudio==2.3.1 --index-url https://download.pytorch.org/whl/cpu
  pip install "audio-separator[cpu]==0.30.2"
) else (
  echo NVIDIA GPU found - installing GPU version.
  pip install torch==2.3.1 torchaudio==2.3.1 --index-url https://download.pytorch.org/whl/cu121
  pip install "audio-separator[gpu]==0.30.2"
)

where ffmpeg >nul 2>nul
if errorlevel 1 winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements

pip install rvc-python==0.1.0 av==12.3.0 "setuptools<70" numpy==1.25.2 pedalboard==0.9.26 pyloudnorm==0.2.0 librosa==0.11.0 soundfile scipy gTTS gradio==5.50.0
echo.
echo === Done. Double-click start.bat to open the app ===
pause
