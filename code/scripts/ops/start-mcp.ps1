# 从源码树启动 MCP 工具服务。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/ops/start-mcp.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$env:PYTHONPATH = (Join-Path $root "backend\src") + [IO.Path]::PathSeparator + $env:PYTHONPATH
Set-Location $root
& $python -m purchase_os.mcp_tools.server
