@echo off
setlocal
cd /d "%~dp0"
if not exist "evaluation\run_slim.py" (
    echo Put this batch file in the RootSight project folder.
    exit /b 1
)
set "failed=0"
REM The first case, checkoutservice_cpu\1, is the SLIM inspired pilot for EQ1 and EQ3.
for %%C in (
    checkoutservice_cpu
    currencyservice_delay
    emailservice_mem
    productcatalogservice_loss
    recommendationservice_disk
) do (
    echo Running SLIM inspired: %%C\1
    python -m evaluation.run_slim --case-dir "..\RCAEval\data\re2-ob\%%C\1"
    if errorlevel 1 (
        echo FAILED: %%C\1
        set /a failed+=1 >nul
    )
)
echo Cases failed: %failed%
if not "%failed%"=="0" exit /b 1
exit /b 0
