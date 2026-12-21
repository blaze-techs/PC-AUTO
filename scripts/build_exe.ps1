# Build the Windows executables natively (recommended for releases).
#
#   powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
#
# Output: dist\windows\PCAuto.exe, VirtualController.exe, TinyTask.exe

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

Write-Host "==> checking Python"
python --version
python -m pip install --upgrade pip | Out-Null
python -m pip install -r packaging\requirements-win.txt

Write-Host "==> building executables"
foreach ($spec in @("PCAuto", "VirtualController", "TinyTask")) {
    Write-Host "--- $spec"
    python -m PyInstaller --clean --noconfirm `
        --distpath dist\windows --workpath build\pyinstaller `
        "packaging\$spec.spec"
}

Write-Host "==> results"
Get-ChildItem dist\windows | Format-Table Name, Length
