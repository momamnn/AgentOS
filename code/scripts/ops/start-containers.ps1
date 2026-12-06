# Build and start MCP, queue worker, assistant worker and OPA.
# Usage:
#   Copy-Item .env.container.example .env.container
#   Copy-Item .env.container.secrets.example .env.container.secrets
#   powershell -ExecutionPolicy Bypass -File scripts/ops/start-containers.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root

$config = Join-Path $root ".env.container"
$secrets = Join-Path $root ".env.container.secrets"
if (-not (Test-Path $config)) {
    throw "Missing .env.container. Copy .env.container.example to .env.container."
}
if (-not (Test-Path $secrets)) {
    throw "Missing .env.container.secrets. Copy .env.container.secrets.example and fill secrets."
}

docker compose --env-file $config --env-file $secrets config --quiet
docker compose --env-file $config --env-file $secrets up -d --build
docker compose --env-file $config --env-file $secrets ps
