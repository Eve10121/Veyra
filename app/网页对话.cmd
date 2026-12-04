@echo off & setlocal & pushd "%~dp0" && "%~dp0..\.python\python.exe" "%~dp0chat_web.py" %* || pause
