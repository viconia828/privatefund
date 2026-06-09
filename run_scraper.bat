@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

set "SCRIPT=%~dp0fund_public_scraper.py"
if not exist "%SCRIPT%" goto missing_script

where python.exe >nul 2>nul
if not errorlevel 1 goto use_python

where py.exe >nul 2>nul
if not errorlevel 1 goto use_py

goto missing_python

:use_python
python.exe "%SCRIPT%"
goto done

:use_py
py.exe -3 "%SCRIPT%"
goto done

:missing_script
echo 未找到 fund_public_scraper.py，请确认 bat 文件位于项目根目录。
pause
exit /b 1

:missing_python
echo 未找到 Python。请先安装 Python 3，或在命令行中使用可用的 Python 运行 fund_public_scraper.py。
pause
exit /b 1

:done
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if not "%EXIT_CODE%"=="0" echo 程序退出码: %EXIT_CODE%
pause
exit /b %EXIT_CODE%
