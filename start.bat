@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Создание виртуального окружения Python 3.14...
    py -3.14 -m venv .venv
    if errorlevel 1 goto :error
)
".venv\Scripts\python.exe" -c "import django, psycopg, dotenv" >nul 2>nul
if errorlevel 1 (
    echo Установка зависимостей...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :error
)
".venv\Scripts\python.exe" setup_local.py --check
if errorlevel 1 (
    echo Для настройки выполните: .venv\Scripts\python.exe setup_local.py
    goto :error
)
".venv\Scripts\python.exe" manage.py check
if errorlevel 1 goto :error
".venv\Scripts\python.exe" manage.py migrate --check
if errorlevel 1 (
    echo Есть неприменённые миграции. Выполните: .venv\Scripts\python.exe setup_local.py
    goto :error
)
echo Откройте http://127.0.0.1:8000/ . Для остановки нажмите Ctrl+C.
".venv\Scripts\python.exe" manage.py runserver 127.0.0.1:8000
if errorlevel 1 goto :error
exit /b 0
:error
echo Запуск не выполнен. Исправьте указанную выше причину.
echo Нажмите любую клавишу, чтобы закрыть окно.
pause >nul
exit /b 1
