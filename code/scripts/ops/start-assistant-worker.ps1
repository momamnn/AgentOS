# 从源码树启动助手队列 worker。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/ops/start-assistant-worker.ps1
# 追加参数：--once / --poll 1.0 / --log-level DEBUG

param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$WorkerArgs
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$env:PYTHONPATH = (Join-Path $root "backend\src") + [IO.Path]::PathSeparator + $env:PYTHONPATH
Set-Location $root
& $python -m purchase_os.runtime.assistant_worker @WorkerArgs
