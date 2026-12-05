# 启动独立工具注册中心，默认 127.0.0.1:8770。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/ops/start-registry.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$env:PYTHONPATH = (Join-Path $root "backend\src") + [IO.Path]::PathSeparator + $env:PYTHONPATH
Set-Location $root
& $python -m purchase_os.runtime.registry_server
