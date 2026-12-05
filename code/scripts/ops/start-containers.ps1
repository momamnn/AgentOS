# 构建并启动 MCP、queue worker、assistant worker 和 OPA。
# 用法：
#   Copy-Item .env.container.example .env
#   powershell -ExecutionPolicy Bypass -File scripts/ops/start-containers.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root

if (-not (Test-Path (Join-Path $root ".env"))) {
    throw "缺少 .env。请先复制 .env.container.example 为 .env 并填写密钥。"
}

docker compose config --quiet
docker compose up -d --build
docker compose ps
