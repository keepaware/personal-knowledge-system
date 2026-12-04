@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0.." >nul
if errorlevel 1 goto folder_failed

if /i "%~1"=="install" goto install
if /i "%~1"=="start" goto start
if /i "%~1"=="demo" goto acceptance
if /i "%~1"=="restore" goto acceptance
if /i "%~1"=="open" goto acceptance
echo 无法识别此操作。请双击项目目录中的“首次安装.bat”或“启动知识库.bat”。
set "result=1"
goto finish

:install
where py.exe >nul 2>&1
if errorlevel 1 goto python_path
py -3 -c "import sys; raise SystemExit(sys.version_info[:2] < (3, 11))" >nul 2>&1
if errorlevel 1 goto python_path
py -3 -X utf8 -m scripts.windows_launcher install
set "result=%errorlevel%"
goto finish

:python_path
where python.exe >nul 2>&1
if errorlevel 1 goto python_failed
python -c "import sys; raise SystemExit(sys.version_info[:2] < (3, 11))" >nul 2>&1
if errorlevel 1 goto python_failed
python -X utf8 -m scripts.windows_launcher install
set "result=%errorlevel%"
goto finish

:python_failed
echo 未找到 Python 3.11 或更新版本。
echo 请从 https://www.python.org/downloads/windows/ 安装，勾选安装界面的 Add Python to PATH，然后重新双击“首次安装.bat”。
set "result=1"
goto finish

:start
if not exist ".venv\Scripts\python.exe" goto not_installed
".venv\Scripts\python.exe" -X utf8 -c "import sys; raise SystemExit(sys.version_info[:2] < (3, 11))" >nul 2>&1
if errorlevel 1 goto broken_venv
".venv\Scripts\python.exe" -X utf8 -m scripts.windows_launcher start
set "result=%errorlevel%"
goto finish

:acceptance
if not exist ".venv\Scripts\python.exe" goto not_installed
".venv\Scripts\python.exe" -X utf8 -c "import sys; raise SystemExit(sys.version_info[:2] < (3, 11))" >nul 2>&1
if errorlevel 1 goto broken_venv
".venv\Scripts\python.exe" -X utf8 -m scripts.acceptance %~1
set "result=%errorlevel%"
goto finish

:not_installed
echo 尚未找到本项目的 Python 虚拟环境。请先双击“首次安装.bat”。
set "result=1"
goto finish

:broken_venv
echo 项目虚拟环境无法运行，可能是 Python 已卸载，或项目移动过。
echo 请将项目中的 .venv 文件夹改名为 .venv-old，再双击“首次安装.bat”。
set "result=1"
goto finish

:folder_failed
echo 无法打开项目目录。请先将下载的 ZIP 完整解压到可以写入的位置。
if not defined PKS_NONINTERACTIVE pause
exit /b 1

:finish
popd >nul
if not defined PKS_NONINTERACTIVE pause
exit /b %result%
