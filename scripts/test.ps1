# Run the engine and desktop tests on Windows without downloading a model.
$ErrorActionPreference = 'Stop'

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    [Console]::Error.WriteLine('uv is needed: https://docs.astral.sh/uv/')
    exit 1
}

$root = Split-Path -Parent $PSScriptRoot
foreach ($suite in @('engine', 'desktop')) {
    Write-Host "== $suite"
    Push-Location (Join-Path $root $suite)
    try {
        uv run pytest -q
        $code = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    if ($code -ne 0) {
        exit $code
    }
}

Write-Host 'All passed.'
exit 0
