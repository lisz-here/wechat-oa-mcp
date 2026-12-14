@echo off
REM 在 Windows 上一键构建 wechat-oa-mcp.exe（需要 Python 3.10+）
REM 用法：双击运行，或在 cmd 中执行 build_exe.bat
setlocal
cd /d "%~dp0"

set PY=python
where py >nul 2>nul && set PY=py -3.11

%PY% -m venv .build-venv || goto :error
.build-venv\Scripts\python -m pip install --quiet -U pip
.build-venv\Scripts\pip install --quiet pyinstaller . || goto :error
.build-venv\Scripts\pyinstaller --onefile --name wechat-oa-mcp ^
    --paths src ^
    --collect-submodules wechat_oa_mcp ^
    --collect-all fastmcp ^
    --collect-all mcp ^
    src\wechat_oa_mcp\__main__.py || goto :error

echo.
echo ============================================
echo 构建完成: dist\wechat-oa-mcp.exe
echo 将 .env.example 复制为 exe 同目录的 .env
echo 填入凭据后双击 exe 即可启动（默认 127.0.0.1:3000）
echo ============================================
goto :eof

:error
echo 构建失败，请确认已安装 Python 3.10+
exit /b 1
