param([Parameter(Mandatory=$true)][ValidateSet('Export','Import')][string]$Action)
$ErrorActionPreference = 'Stop'
if (!(Test-Path .\compose.yaml) -or !(Test-Path .\.env)) { throw 'Run in project root with original .env' }
function Invoke-MuraCompose {
    & docker compose @args
    if ($LASTEXITCODE -ne 0) { throw 'Compose failed. Stop here and inspect the output.' }
}
$backup = './backups/local.dump'
$remote = '/tmp/mura-transfer.dump'
if ($Action -eq 'Export') {
    if (Test-Path $backup) { throw 'Preserve the previous dump elsewhere first' }
    $owner = Invoke-MuraCompose exec -T db printenv POSTGRES_USER
    $database = Invoke-MuraCompose exec -T db printenv POSTGRES_DB
    if (!$owner -or !$database -or $database -eq 'mura') { throw 'Expected the original running DB' }
    New-Item -ItemType Directory -Force -Path './backups' | Out-Null
    Invoke-MuraCompose stop api
    Invoke-MuraCompose exec -T db pg_dump -Fc -a -n public -U $owner -d $database -f $remote
    Invoke-MuraCompose exec -T db pg_restore -l $remote | Out-Null
    Invoke-MuraCompose cp "db:$remote" $backup
    if ((Get-Item $backup).Length -eq 0) { throw 'Empty backup' }
    Invoke-MuraCompose exec -T db rm -f $remote
    Write-Host 'Exported backups/local.dump. API stopped. Keep the original volume.'
    exit 0
}
if (!(Test-Path $backup)) { throw 'Missing backups/local.dump' }
Invoke-MuraCompose build api
Invoke-MuraCompose up -d --wait db
$target = Invoke-MuraCompose exec -T db printenv POSTGRES_DB
if ($target -ne 'mura') { throw 'Wrong target database' }
Invoke-MuraCompose run --rm --no-deps setup python -c 'from app.database import connect; from app.migrations import install; install(connect())'
$rows = Invoke-MuraCompose exec -T db psql -U mura_owner -d mura -Atqc 'SELECT EXISTS(SELECT FROM users UNION ALL SELECT FROM venues UNION ALL SELECT FROM tags UNION ALL SELECT FROM audit_log)'
if ($rows -ne 'f') { throw 'Target must be empty. No data imported.' }
Invoke-MuraCompose cp $backup "db:$remote"
Invoke-MuraCompose exec -T db pg_restore -U mura_owner -d mura --data-only --no-owner --no-acl --disable-triggers --single-transaction --exit-on-error $remote
Invoke-MuraCompose exec -T db rm -f $remote
Invoke-MuraCompose exec -T db psql -U mura_owner -d mura -v ON_ERROR_STOP=1 -c 'REFRESH MATERIALIZED VIEW public.mv_daily_sales'
Invoke-MuraCompose cp ./db/checks/reconcile.sql db:/tmp/reconcile.sql
Invoke-MuraCompose exec -T db psql -U mura_owner -d mura -v ON_ERROR_STOP=1 -f /tmp/reconcile.sql
Write-Host 'Check PASS and amounts. Then run scripts/start.ps1.'
