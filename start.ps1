# One-command launcher: sets up dependencies on first run, then starts the
# producer and the viewer and opens the browser. Ctrl+C stops both.
param([ValidateSet("linear", "radar")][string]$Scenario = "linear", [ValidateRange(1,1024)][int]$Tracks = 25, [switch]$Live)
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

$producerArgs = @("backend\stream.py", "--scenario", $Scenario)
if ($PSBoundParameters.ContainsKey("Tracks")) { $producerArgs += @("--tracks", $Tracks) }
if ($Live) {
  if ($Tracks -gt $(if ($Scenario -eq "radar") { 25 } else { 32 })) { throw "Live mode allows up to 32 linear or 25 radar tracks." }
  $producerArgs += "--live"
}
$producer = Start-Process -FilePath $py -ArgumentList $producerArgs -NoNewWindow -PassThru
try {
  Write-Host "Producer running ($Scenario scenario$(if ($Live) { ", live" })). Opening the viewer; press Ctrl+C to stop."
  Push-Location frontend
  node node_modules\vite\bin\vite.js --host 127.0.0.1 --open
} finally {
  Pop-Location
  if (-not $producer.HasExited) { Stop-Process -Id $producer.Id -Force }
}
