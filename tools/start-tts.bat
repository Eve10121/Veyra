@echo off
rem ============================================================
rem  Start GPT-SoVITS TTS service manually (same as the
rem  "Start service" button in the app panel).
rem
rem  Why this file exists: auto-start depends on the app owning
rem  the child process. If the app itself was launched by some
rem  other tool/session, the child gets killed. Starting it here
rem  runs it in your normal session.
rem
rem  NOTE: keep this file ASCII-only. Chinese text in a .bat is
rem  parsed with the console codepage (GBK here) and turns into
rem  garbled commands.
rem ============================================================
setlocal
set "ROOT=D:\gpt-sovits"
set "GSVHOME=%ROOT%\GPT-SoVITS-main"
set "PY=%ROOT%\venv\Scripts\python.exe"
rem Which yaml to load comes from the app's own config (data\config\tts.json),
rem so this manual start uses the same model as the in-app "start service" button.
rem Hardcoding tts_infer_v4.yaml was wrong: it silently ran the stock v4 weights
rem against whatever reference audio the app was configured with.
set "APPCFG=D:\Veyra\data\config\tts.json"
set "CONFNAME="
if exist "%APPCFG%" for /f "tokens=2 delims=:" %%A in ('findstr "server_config" "%APPCFG%"') do set "CONFNAME=%%A"
if defined CONFNAME set "CONFNAME=%CONFNAME:"=%"
if defined CONFNAME set "CONFNAME=%CONFNAME: =%"
if not defined CONFNAME set "CONFNAME=tts_infer_v4.yaml"
set "CONF=%GSVHOME%\%CONFNAME%"

if not exist "%PY%" goto nopy
if not exist "%CONF%" goto noconf

cd /d "%GSVHOME%"
set PYTHONIOENCODING=utf-8
set PYTHONUNBUFFERED=1
echo Starting TTS service...
echo First start takes 40-60 seconds. Wait for this line:
echo   Uvicorn running on http://127.0.0.1:9880
echo Keep this window open. Closing it stops the service.
echo.
"%PY%" api_v2.py -a 127.0.0.1 -p 9880 -c "%CONF%"
echo.
echo Service exited.
pause
goto :eof

:nopy
echo Cannot find: %PY%
pause
goto :eof

:noconf
echo Cannot find: %CONF%
pause
goto :eof
