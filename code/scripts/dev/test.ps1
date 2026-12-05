# 本地测试：由 scripts/run_tests.py 起隔离 MCP、跑 unittest 并清理。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/test.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
Push-Location $root
try {
    & $python "scripts\dev\run_tests.py"
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
