@echo off
cd /d "%~dp0"
py -m venv .venv || exit /b 1
call .venv\Scripts\activate.bat
python -m pip install -r requirements.txt pyinstaller || exit /b 1
pyinstaller --noconfirm PBSEditor.spec || exit /b 1
echo.
echo Done: dist\PBSEditor.exe
