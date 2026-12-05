# 从源码树启动采购/工单队列 worker。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/ops/start-queue.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$env:PYTHONPATH = (Join-Path $root "backend\src") + [IO.Path]::PathSeparator + $env:PYTHONPATH
Set-Location $root
& $python -m purchase_os.runtime.queue_worker
