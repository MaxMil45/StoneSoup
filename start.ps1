# One-command launcher: sets up dependencies on first run, then starts the
# producer and the viewer and opens the browser. Ctrl+C stops both.
param([ValidateSet("linear", "radar")][string]$Scenario = "linear", [ValidateRange(1,1024)][int]$Tracks = 25)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot "backend\.venv\Scripts\python.exe"

function Assert-Ok($message) { if ($LASTEXITCODE) { throw $message } }

if (-not (Test-Path $py)) {
  Write-Host "Creating the Python environment (first run only)..."
  if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv backend\.venv }
  else { python -m venv backend\.venv }
  Assert-Ok "Could not create a virtual environment. Install Python 3.11 or newer."
}
& $py -c "import stonesoup, websockets, scipy" 2>$null
if ($LASTEXITCODE) {
  Write-Host "Installing Python packages (first run only)..."
  & $py -m pip install -r backend\requirements.txt
  Assert-Ok "pip install failed."
}
if (-not (Test-Path frontend\node_modules\vite)) {
  Write-Host "Installing viewer packages (first run only)..."
  Push-Location frontend
  try { npm ci; Assert-Ok "npm ci failed. Install Node 24 or newer." } finally { Pop-Location }
}

$producer = Start-Process -FilePath $py -ArgumentList "backend\stream.py", "--scenario", $Scenario, "--tracks", $Tracks -NoNewWindow -PassThru
try {
  Write-Host "Producer running ($Scenario scenario). Opening the viewer; press Ctrl+C to stop."
  Push-Location frontend
  node node_modules\vite\bin\vite.js --host 127.0.0.1 --open
} finally {
  Pop-Location
  if (-not $producer.HasExited) { Stop-Process -Id $producer.Id -Force }
}
