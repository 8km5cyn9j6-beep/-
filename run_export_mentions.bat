@echo off
setlocal
cd /d "%~dp0"
python "export_wechat_mentions.py"
exit /b %ERRORLEVEL%
