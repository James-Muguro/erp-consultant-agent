param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs
)

$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repositoryRoot ".venv\Scripts\python.exe"
$container = "erp-test-postgres"

if (-not (Test-Path $python)) {
    throw "Project virtual-environment Python was not found."
}

$running = docker ps --filter "name=$container" --format "{{.Names}}"
if (-not ($running -contains $container)) {
    docker start $container | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not start the local PostgreSQL test container."
    }
}

$bindings = docker port $container "5432/tcp"
if ($LASTEXITCODE -ne 0 -or -not $bindings) {
    throw "The local PostgreSQL container must publish host port 5433."
}
$hostPorts = @($bindings | ForEach-Object { ($_ -split ":")[-1] })
if ($hostPorts -notcontains "5433" -or @($hostPorts | Where-Object { $_ -ne "5433" }).Count -gt 0) {
    throw "The local PostgreSQL container must publish host port 5433."
}

$containerEnvironment = docker inspect $container --format '{{range .Config.Env}}{{println .}}{{end}}'
if ($LASTEXITCODE -ne 0) {
    throw "Could not read the local PostgreSQL container environment."
}
$databaseEnvironment = @{}
foreach ($entry in $containerEnvironment) {
    if ($entry -match '^([^=]+)=(.*)$') {
        $databaseEnvironment[$matches[1]] = $matches[2]
    }
}
foreach ($key in @("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")) {
    if (-not $databaseEnvironment.ContainsKey($key) -or
        [string]::IsNullOrWhiteSpace($databaseEnvironment[$key])) {
        throw "The local PostgreSQL container is missing $key."
    }
}

$user = [Uri]::EscapeDataString($databaseEnvironment["POSTGRES_USER"])
$password = [Uri]::EscapeDataString($databaseEnvironment["POSTGRES_PASSWORD"])
$database = [Uri]::EscapeDataString($databaseEnvironment["POSTGRES_DB"])
$oldDatabaseUrl = [Environment]::GetEnvironmentVariable("DATABASE_URL", "Process")

try {
    $env:DATABASE_URL = "postgresql+psycopg2://${user}:${password}@localhost:5433/${database}"
    Push-Location $repositoryRoot
    try {
        & $python -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) {
            exit $LASTEXITCODE
        }
        & $python -m pytest -q @PytestArgs
        exit $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
}
finally {
    [Environment]::SetEnvironmentVariable("DATABASE_URL", $oldDatabaseUrl, "Process")
    $databaseEnvironment.Clear()
    $user = $null
    $password = $null
    $database = $null
    $containerEnvironment = $null
}
