@echo off
cd /d "%~dp0"
python scripts\fit_calibrators.py
if errorlevel 1 goto :err
python scripts\run_experiments.py --split test
if errorlevel 1 goto :err
python scripts\run_experiments.py --split unanswerable
if errorlevel 1 goto :err
python scripts\summarize_calibration.py
python scripts\run_robustness.py
if errorlevel 1 goto :err
python scripts\statistical_tests.py
python scripts\run_second_sample.py
python scripts\run_blind_memory.py
python scripts\blind_calibration.py
if errorlevel 1 goto :err
python scripts\make_figures.py
python scripts\make_manifest.py
echo.
echo All experiments finished. Results are in the results folder.
pause
exit /b 0
:err
echo Experiment failed. Please check the error messages above.
pause
exit /b 1
