$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
docker compose version
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose v2 required' }
docker info --format '{{.ServerVersion}}'
if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop (Linux containers)' }
function New-ParterLocalPassword {
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $bytes = New-Object byte[] 24
        $rng.GetBytes($bytes)
        return [BitConverter]::ToString($bytes).Replace('-', '')
    } finally { $rng.Dispose() }
}
if (-not (Test-Path .env)) {
    @("POSTGRES_PASSWORD=$(New-ParterLocalPassword)", "DB_PASSWORD=$(New-ParterLocalPassword)", 'API_PORT=8000', 'PG_HOST_PORT=5433') | Set-Content -Encoding ascii .env
}
$demoLine = Get-Content .env | Where-Object { $_ -match '^DEMO_PASSWORD=' } | Select-Object -Last 1
if (-not $demoLine) {
    $demoLine = "DEMO_PASSWORD=$(New-ParterLocalPassword)"
    Add-Content -Path .env -Value ("`r`n" + $demoLine) -Encoding ascii
}
if ($demoLine -eq 'DEMO_PASSWORD=') { throw 'Set a local DEMO_PASSWORD in .env' }
docker compose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Check .env and compose.yaml' }
docker compose up --build -d --wait
if ($LASTEXITCODE -ne 0) { docker compose logs --tail 35; throw 'Startup failed' }
docker compose ps
docker compose run --rm --no-deps setup
if ($LASTEXITCODE -ne 0) { throw 'Schema or demo profiles failed' }
$env:DEMO_PASSWORD = $demoLine.Substring(14)
docker compose exec -T -e DEMO_PASSWORD api python -m pytest -q -p no:cacheprovider
$testResult = $LASTEXITCODE
Remove-Item Env:DEMO_PASSWORD
if ($testResult -ne 0) { throw 'Startup tests failed' }
