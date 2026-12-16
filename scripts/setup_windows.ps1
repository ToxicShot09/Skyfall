# Set up Skyfall on Windows: Python packages, llama.cpp, and a Start menu entry.
# Safe to run again, for example after an update. Needs no administrator rights.
#
#     powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Desktop = Join-Path $Root "desktop"

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program did not finish (exit code $LASTEXITCODE)." }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv is not installed. Install it, open a new terminal, and run this script again:"
    Write-Host "    winget install astral-sh.uv"
    exit 1
}
if (-not (Test-Path (Join-Path $env:SystemRoot "System32\msvcp140.dll"))) {
    Write-Host "The Microsoft Visual C++ runtime is missing. Install it and run this script again:"
    $Arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "x64" }
    Write-Host "    winget install Microsoft.VCRedist.2015+.$Arch"
    exit 1
}

Write-Host "Installing the Python packages..."
Invoke-Checked "uv" @("sync", "--project", $Desktop, "--no-dev")
$Scripts = Join-Path $Desktop ".venv\Scripts"
$Python = Join-Path $Scripts "python.exe"

Write-Host "Installing llama.cpp, which runs the model..."
Invoke-Checked $Python @("-m", "skyfall_engine.llama_runtime")

$Icon = Join-Path $env:LOCALAPPDATA "Skyfall\skyfall.ico"
Invoke-Checked $Python @("-m", "skyfall_desktop.icon", $Icon)
$Programs = [Environment]::GetFolderPath("Programs")
$Shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Programs "Skyfall.lnk"))
$Shortcut.TargetPath = Join-Path $Scripts "pythonw.exe"
$Shortcut.Arguments = "-m skyfall_desktop"
$Shortcut.WorkingDirectory = $Root
$Shortcut.IconLocation = $Icon
$Shortcut.Description = "Tell your computer what to do"
$Shortcut.Save()

Write-Host ""
Write-Host "Done. Open Skyfall from the Start menu. The first launch downloads about 4.5 GB of models."
Write-Host "To see what works on this computer:"
Write-Host "    & `"$Python`" -m skyfall_desktop --check"
