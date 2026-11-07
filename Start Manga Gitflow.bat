@echo off
setlocal
pushd "%~dp0" || goto fail

node -e "process.exit(Number(process.versions.node.split('.')[0]) >= 22 ? 0 : 1)"
if errorlevel 1 (
    echo Manga Gitflow requires Node.js 22 or newer on PATH.
    goto fail
)

node scripts\start-windows.mjs
if errorlevel 1 goto fail
popd
exit /b 0

:fail
echo.
echo Manga Gitflow could not start or stopped with an error. See the output above.
pause
exit /b 1
