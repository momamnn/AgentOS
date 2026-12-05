# 从源码树启动界面和 API；前端保持在顶层 frontend/。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/ops/start-server.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$frontend = Join-Path $root "frontend"
if (Test-Path $frontend) {
    $env:PURCHASE_OS_FRONTEND_DIR = $frontend
}
$env:PURCHASE_OS_EXAMPLES_DIR = Join-Path $root "examples"
$env:PYTHONPATH = (Join-Path $root "backend\src") + [IO.Path]::PathSeparator + $env:PYTHONPATH
Set-Location $root
& $python -m purchase_os.api.server
