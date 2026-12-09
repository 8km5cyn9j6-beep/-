@echo off
setlocal
cd /d "%~dp0"
python "export_wechat_mentions.py"
echo.
echo ExitCode=%ERRORLEVEL%
pause
exit /b %ERRORLEVEL%
