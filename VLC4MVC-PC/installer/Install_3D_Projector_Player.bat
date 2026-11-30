@echo off
setlocal EnableDelayedExpansion
title VLC4MVC-PC: 3D Projector Player Setup

:: Ensure Administrative Privileges
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [INFO] Requesting Administrator privileges...
    powershell -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)

echo ===============================================================================
echo   VLC4MVC-PC: 3D Frame-Packed Projector Player Installer
echo   Imagined by writesimplybcc
echo ===============================================================================
echo.

set "SCRIPT_DIR=%~dp0"
set "SHADERS_DIR=%SCRIPT_DIR%..\shaders"
set "TOOLS_DIR=%SCRIPT_DIR%..\tools"
set "DOCS_DIR=%SCRIPT_DIR%..\docs"

:: Ensure setup_files directory exists
if not exist "%SCRIPT_DIR%setup_files" mkdir "%SCRIPT_DIR%setup_files"

:: 1. Install MPC-BE x64
echo [1/5] Checking MPC-BE (64-bit Media Player)...
if not exist "%SCRIPT_DIR%setup_files\mpc-be\MPC-BE.1.9.3.x64.exe" (
    echo       Downloading MPC-BE 64-bit...
    mkdir "%SCRIPT_DIR%setup_files\mpc-be" 2>nul
    curl.exe -sL -o "%SCRIPT_DIR%setup_files\mpc-be-installer.zip" "https://github.com/Aleksoid1978/MPC-BE/releases/download/1.9.3/MPC-BE.1.9.3.x64-installer.zip"
    powershell -NoProfile -Command "Expand-Archive -Path '%SCRIPT_DIR%setup_files\mpc-be-installer.zip' -DestinationPath '%SCRIPT_DIR%setup_files\mpc-be' -Force"
    del "%SCRIPT_DIR%setup_files\mpc-be-installer.zip" 2>nul
)

if exist "%SCRIPT_DIR%setup_files\mpc-be\MPC-BE.1.9.3.x64.exe" (
    echo       Installing MPC-BE silently...
    "%SCRIPT_DIR%setup_files\mpc-be\MPC-BE.1.9.3.x64.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
    echo       MPC-BE installed successfully.
) else (
    echo       [WARN] MPC-BE installer executable not found.
)

:: 2. Deploy & Register MPC Video Renderer (DirectX 11)
echo [2/5] Checking MPC Video Renderer (DirectX 11)...
if not exist "%SCRIPT_DIR%setup_files\mpc-vr\MpcVideoRenderer64.ax" (
    echo       Downloading MPC Video Renderer...
    mkdir "%SCRIPT_DIR%setup_files\mpc-vr" 2>nul
    curl.exe -sL -o "%SCRIPT_DIR%setup_files\mpc-vr.zip" "https://github.com/Aleksoid1978/VideoRenderer/releases/download/0.11.1/MpcVideoRenderer-0.11.1.2636.zip"
    powershell -NoProfile -Command "Expand-Archive -Path '%SCRIPT_DIR%setup_files\mpc-vr.zip' -DestinationPath '%SCRIPT_DIR%setup_files\mpc-vr' -Force"
    del "%SCRIPT_DIR%setup_files\mpc-vr.zip" 2>nul
)

set "MPC_DIR=C:\Program Files\MPC-BE x64"
if not exist "%MPC_DIR%" set "MPC_DIR=C:\Program Files (x86)\MPC-BE"
if not exist "%MPC_DIR%" mkdir "%MPC_DIR%"

if exist "%SCRIPT_DIR%setup_files\mpc-vr\MpcVideoRenderer64.ax" (
    copy /y "%SCRIPT_DIR%setup_files\mpc-vr\MpcVideoRenderer64.ax" "%MPC_DIR%\" >nul
    regsvr32.exe /s "%MPC_DIR%\MpcVideoRenderer64.ax"
    echo       MPC Video Renderer registered with Windows DirectShow.
) else (
    echo       [WARN] MpcVideoRenderer64.ax not found.
)

:: 3. Deploy 3D Frame Packing HLSL Shaders
echo [3/5] Installing 3D Frame-Packing Shaders (1920x2205 / 45-line gap)...
mkdir "%APPDATA%\MPC-BE\Shaders11" >nul 2>&1
mkdir "%MPC_DIR%\Shaders11" >nul 2>&1

if exist "%SHADERS_DIR%\FramePacking_TAB_45.hlsl" (
    copy /y "%SHADERS_DIR%\*.hlsl" "%APPDATA%\MPC-BE\Shaders11\" >nul
    copy /y "%SHADERS_DIR%\*.hlsl" "%MPC_DIR%\Shaders11\" >nul
    echo       Shaders deployed to MPC-BE Shaders11 directory.
) else (
    echo       [WARN] Shader files not found in %SHADERS_DIR%.
)

:: 4. Deploy CRU (Custom Resolution Utility) & 3D Timings
echo [4/5] Checking Custom Resolution Utility (CRU)...
set "CRU_DIR=C:\Tools\CRU"
mkdir "%CRU_DIR%" >nul 2>&1

if not exist "%SCRIPT_DIR%setup_files\cru\CRU.exe" (
    echo       Downloading CRU...
    mkdir "%SCRIPT_DIR%setup_files\cru" 2>nul
    curl.exe -sL -o "%SCRIPT_DIR%setup_files\cru.zip" "https://www.monitortests.com/download/cru/cru-1.5.2.zip"
    powershell -NoProfile -Command "Expand-Archive -Path '%SCRIPT_DIR%setup_files\cru.zip' -DestinationPath '%SCRIPT_DIR%setup_files\cru' -Force"
    del "%SCRIPT_DIR%setup_files\cru.zip" 2>nul
)

if exist "%SCRIPT_DIR%setup_files\cru\CRU.exe" (
    xcopy /s /y "%SCRIPT_DIR%setup_files\cru\*" "%CRU_DIR%\" >nul
)
if exist "%TOOLS_DIR%\HDMI_1.4a_1920x2205_Timings.txt" (
    copy /y "%TOOLS_DIR%\HDMI_1.4a_1920x2205_Timings.txt" "%CRU_DIR%\" >nul
)
if exist "%DOCS_DIR%\PROJECTOR_SETUP_GUIDE.md" (
    copy /y "%DOCS_DIR%\PROJECTOR_SETUP_GUIDE.md" "%CRU_DIR%\" >nul
)

:: 5. Create Desktop Shortcuts
echo [5/5] Creating Desktop Shortcuts...
powershell -NoProfile -Command ^
    "$ws = New-Object -ComObject WScript.Shell; " ^
    "$desk = [Environment]::GetFolderPath('Desktop'); " ^
    "$s1 = $ws.CreateShortcut(\"$desk\3D Frame-Packed Player.lnk\"); " ^
    "$s1.TargetPath = '%MPC_DIR%\mpc-be64.exe'; " ^
    "$s1.Description = '3D Frame-Packed Projector Player (VLC4MVC-PC)'; " ^
    "$s1.Save(); " ^
    "$s2 = $ws.CreateShortcut(\"$desk\CRU - 3D Timing Utility.lnk\"); " ^
    "$s2.TargetPath = '%CRU_DIR%\CRU.exe'; " ^
    "$s2.WorkingDirectory = '%CRU_DIR%'; " ^
    "$s2.Description = 'Custom Resolution Utility for 1920x2205 3D'; " ^
    "$s2.Save();"

echo       Created: '3D Frame-Packed Player' on Desktop
echo       Created: 'CRU - 3D Timing Utility' on Desktop
echo.
echo ===============================================================================
echo   INSTALLATION COMPLETE!
echo ===============================================================================
echo.
echo   NEXT STEPS TO FORCE 3D ON YOUR PROJECTOR:
echo   1. Double-click 'CRU - 3D Timing Utility' on Desktop.
echo   2. Add the custom resolution: 1920 x 2205 @ 23.976Hz
echo      (See C:\Tools\CRU\HDMI_1.4a_1920x2205_Timings.txt for exact timings).
echo   3. Launch '3D Frame-Packed Player':
echo      - Go to View -> Options -> Output -> Select 'MPC Video Renderer'.
echo      - Go to Shaders -> Select 'FramePacking_TAB_45'.
echo   4. Go Fullscreen: Your projector will lock into Hardware 3D Frame Packing!
echo.
pause
