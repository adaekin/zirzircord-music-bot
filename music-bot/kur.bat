@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
  echo venv olusturuluyor...
  python -m venv venv || (echo Python bulunamadi. https://www.python.org adresinden Python 3.10+ kur. & pause & exit /b 1)
)
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install -r requirements.txt
echo.
echo Kurulum tamam. Botu baslatmak icin baslat.bat calistir.
pause
