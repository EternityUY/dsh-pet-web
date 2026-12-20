# Start dsh-pet-web with a Python that already has the dependencies.
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$candidates = @()
if ($env:DSH_PET_PYTHON) { $candidates += $env:DSH_PET_PYTHON }
$candidates += @(
  (Join-Path $env:USERPROFILE "Anaconda3\python.exe"),
  (Join-Path $env:USERPROFILE "miniconda3\python.exe"),
  (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
  (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe")
)
$onPath = Get-Command python -ErrorAction SilentlyContinue
if ($onPath) { $candidates += $onPath.Source }

$python = $null
foreach ($candidate in $candidates) {
  if (-not $candidate) { continue }
  if (-not (Test-Path -LiteralPath $candidate)) { continue }
  & $candidate -c "import fastapi, uvicorn, httpx, edge_tts, numpy" 2>$null
  if ($LASTEXITCODE -eq 0) {
    $python = $candidate
    break
  }
}

if (-not $python) {
  Write-Host ""
  Write-Host "No Python with fastapi/uvicorn/httpx/edge-tts/numpy was found." -ForegroundColor Yellow
  Write-Host "Install them with:"
  Write-Host '  C:\Users\uygm2\Anaconda3\python.exe -m pip install -r requirements.txt'
  Write-Host ""
  Write-Host "Or set DSH_PET_PYTHON to the full path of a suitable python.exe."
  exit 1
}

Write-Host "Using Python: $python"
Write-Host "Working dir: $PSScriptRoot"
& $python -u app.py
exit $LASTEXITCODE
