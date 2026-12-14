@echo off
setlocal
pushd "%~dp0..\..\.." || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m tik_manager4 %*
) else (
    python -m tik_manager4 %*
)
set "status=%errorlevel%"
popd
if not "%status%"=="0" pause
exit /b %status%
