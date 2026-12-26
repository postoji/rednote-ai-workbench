@echo off
cd /d "%~dp0"
set "COOKIES_PATH=%~dp0cookies.json"
echo ==========================================
echo   Xiaohongshu Login Tool (cookies.json)
echo   Scan QR code with Xiaohongshu app.
echo ==========================================
echo.
"%~dp0xiaohongshu-login-windows-amd64.exe"
echo.
if exist "%~dp0cookies.json" (
    echo [OK] cookies.json saved! Upload it to /opt/xiaohongshu-mcp/cookies.json
) else (
    echo [INFO] cookies.json not found yet.
)
pause
