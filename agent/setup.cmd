@echo off
rem HERV DASH agent, first run on a PC without Python: installs Python 3.12 for this user (no admin needed) and the browser tool,
rem then starts the agent. "HERV DASH.exe" runs this by itself when it finds no Python; it can also be double-clicked.
chcp 65001 >nul
cd /d "%~dp0"
title HERV DASH 준비
set "PYDIR=%LOCALAPPDATA%\Programs\Python\Python312"
if exist "%PYDIR%\pythonw.exe" goto tools
echo [1/3] Python 받는 중... (1~2분)
set "PYSETUP=%TEMP%\herv_python_setup.exe"
del "%PYSETUP%" >nul 2>&1
for %%V in (3.12.10 3.12.9 3.12.8) do (
  if not exist "%PYSETUP%" curl -L -f -s -o "%PYSETUP%" https://www.python.org/ftp/python/%%V/python-%%V-amd64.exe
  if not exist "%PYSETUP%" powershell -NoProfile -Command "try { [Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/%%V/python-%%V-amd64.exe' -OutFile '%PYSETUP%' } catch { }"
)
if not exist "%PYSETUP%" (
  echo Python을 받지 못했어요. 인터넷 연결을 확인하고 다시 실행해 주세요.
  pause
  exit /b 1
)
echo [1/3] Python 설치 중...
"%PYSETUP%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=0 Include_test=0 Include_doc=0 Shortcuts=0
del "%PYSETUP%" >nul 2>&1
if not exist "%PYDIR%\pythonw.exe" (
  echo Python 설치가 끝나지 않았어요. 다시 실행해 주세요.
  pause
  exit /b 1
)
:tools
echo [2/3] 브라우저 도구 설치 중...
"%PYDIR%\python.exe" -m pip install --quiet --disable-pip-version-check playwright
if errorlevel 1 (
  echo 브라우저 도구를 설치하지 못했어요. 인터넷 연결을 확인하고 다시 실행해 주세요.
  pause
  exit /b 1
)
echo [3/3] Firefox 받는 중... (1~2분)
"%PYDIR%\python.exe" -m playwright install firefox
if errorlevel 1 (
  echo Firefox를 받지 못했어요. 인터넷 연결을 확인하고 다시 실행해 주세요.
  pause
  exit /b 1
)
echo 준비 끝. 에이전트를 켜요.
start "" "%PYDIR%\pythonw.exe" "%~dp0dash_agent.pyw"
exit /b 0
