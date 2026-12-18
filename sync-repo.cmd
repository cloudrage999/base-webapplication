@echo off
rem Brings this repository (.git and every file) up to date with the commits Claude delivered in .sync\.
rem Double-click it after Claude says an update is ready. Safe to run any time; with nothing delivered it only says so.
setlocal
cd /d "%~dp0"
rem first run in a new folder: start an empty repository the bundle fills
if not exist ".git" git init -q
set "B=.sync\app-base.bundle"

if not exist "%B%" (
  echo Nothing new to load: the repository is already up to date.
  goto cleanup
)
git config core.filemode false
git config core.autocrlf false
git bundle verify -q "%B%" || goto fail
git fetch -q --update-head-ok "%B%" "+refs/heads/*:refs/heads/*" "+refs/tags/*:refs/tags/*" || goto fail
git checkout -q -f develop || goto fail
git reset -q --hard develop || goto fail
del /q "%B%"
echo.
echo Up to date on 'develop':
git log --oneline -3

:cleanup
rem one-time: files the earlier sync setup left next to this folder
for %%F in ("..\app-base.bundle" "..\sync-repo.cmd" "..\sync-repo.ps1" "..\app-base.branch") do if exist %%F del /q %%F
echo.
for /f %%N in ('git status --porcelain ^| find /c /v ""') do echo Uncommitted changes: %%N
echo.
pause
exit /b 0

:fail
echo.
echo Something went wrong (see above). Nothing was deleted; tell Claude what it says.
pause
exit /b 1
