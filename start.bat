@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt
if not exist results\calibrators (
  python scripts\fit_calibrators.py
)
echo.
echo Starting STAR-KG web server at http://127.0.0.1:8000 ...
start "" http://127.0.0.1:8000
python -m star_kg.server
pause
