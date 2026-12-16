# Install Skyfall on Windows with one command.
#
# From a copy of the repository:
#     powershell -ExecutionPolicy Bypass -File install.ps1
# Or without one (it is cloned into %USERPROFILE%\.skyfall):
#     irm https://raw.githubusercontent.com/ToxicShot09/skyfall/main/install.ps1 | iex
#
# What it does: installs uv if it is missing (into your user folder), fetches the Python
# packages and llama.cpp, adds Skyfall to the Start menu, and downloads the models (about
# 4.5 GB) so the first launch is quick. Needs no administrator rights. Safe to run again.
#
# Options, as environment variables:
#     SKYFALL_HOME          where to clone the repository (default %USERPROFILE%\.skyfall)
#     SKYFALL_SKIP_MODELS=1 do not download the models now; the first launch will
$ErrorActionPreference = "Stop"

$Repo = if ($env:SKYFALL_REPO) { $env:SKYFALL_REPO } else { "https://github.com/ToxicShot09/skyfall.git" }

function Say([string]$Text) { Write-Host ""; Write-Host $Text -ForegroundColor Cyan }
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program did not finish (exit code $LASTEXITCODE)." }
}

# --- The repository ---------------------------------------------------------------------
# Run from inside a copy, use that copy. Piped from the web, there is none: clone or update one.
$Root = $null
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "engine\pyproject.toml"))) {
    $Root = $PSScriptRoot
} else {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Host "git is not installed. Install it, open a new terminal, and run this again:"
        Write-Host "    winget install Git.Git"
        exit 1
    }
    $Root = if ($env:SKYFALL_HOME) { $env:SKYFALL_HOME } else { Join-Path $env:USERPROFILE ".skyfall" }
    if (Test-Path (Join-Path $Root ".git")) {
        Say "Updating Skyfall in $Root"
        Invoke-Checked "git" @("-C", $Root, "pull", "--ff-only")
    } else {
        Say "Downloading Skyfall into $Root"
        Invoke-Checked "git" @("clone", "--depth", "1", $Repo, $Root)
    }
}

# --- uv, which manages Python and its packages -------------------------------------------
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Say "Installing uv"
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    # The installer changes PATH for new terminals only; add its folder to this one.
    $env:Path = (Join-Path $env:USERPROFILE ".local\bin") + ";" + $env:Path
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host "uv was installed but cannot be found. Open a new terminal and run this again."
        exit 1
    }
}

# --- The app ----------------------------------------------------------------------------
& (Join-Path $Root "scripts\setup_windows.ps1")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$Python = Join-Path $Root "desktop\.venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { exit 1 }  # setup stopped with instructions of its own

# --- The models --------------------------------------------------------------------------
if ($env:SKYFALL_SKIP_MODELS -eq "1") {
    Write-Host "Skipping the models: the first launch will download them (about 4.5 GB)."
} else {
    Say "Downloading the models (about 4.5 GB the first time)"
    Invoke-Checked $Python @("-m", "skyfall_engine.prefetch")
}

Say "Skyfall is installed."
Write-Host "Open it from the Start menu. Type a task and press Enter, or hold the right Ctrl key and speak."
Write-Host "Press Esc twice to stop a task at any time."
