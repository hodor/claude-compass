@echo off
rem Runs the compass CLI beside this file, so cmd and PowerShell can call
rem compass directly. Uses python, or the py launcher when python is absent.
rem The arguments are expanded outside any parenthesized block, so an
rem argument holding a parenthesis reaches the CLI unchanged.
setlocal
where python >nul 2>nul
if errorlevel 1 goto py_launcher
python "%~dp0compass" %*
exit /b %errorlevel%
:py_launcher
py -3 "%~dp0compass" %*
exit /b %errorlevel%
