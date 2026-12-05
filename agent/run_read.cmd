@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem First run asks for the dashboard token once and keeps it in token.txt next to this file.
if not exist token.txt (
  set /p TOKEN=대시보드 토큰을 붙여넣고 Enter ^(처음 한 번만^): 
  > token.txt (echo %TOKEN%)
)
set /p TOKEN=<token.txt
python -c "import playwright" >nul 2>&1 || (pip install playwright && python -m playwright install firefox)
python violet_read.py --server https://hcw.up.railway.app --token %TOKEN% --all --loop 60
pause
