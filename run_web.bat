@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Запуск веб-приложения "Магазин разливного пива и шаурмы"...
echo Откройте в браузере: http://127.0.0.1:5000
start "" http://127.0.0.1:5000
set API_MODE=live
python -m web.app
pause
