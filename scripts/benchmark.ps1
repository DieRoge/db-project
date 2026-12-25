# Run from Windows PowerShell after scripts/start.ps1.
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$folder = New-Item -ItemType Directory -Path "db/perf/plans/$stamp" -Force
docker compose build api
if ($LASTEXITCODE -ne 0) { throw 'Could not build the shared API/setup image.' }
docker compose run --rm -T --no-deps -v "$($folder.FullName):/results" setup python -m app.benchmark --output /results
if ($LASTEXITCODE -ne 0) { throw 'Benchmark failed. Check the logs and whether mura_perf is in use.' }
if (-not (Test-Path (Join-Path $folder.FullName 'results.csv'))) { throw 'Results not saved.' }
Write-Host "Results: $($folder.FullName)"
