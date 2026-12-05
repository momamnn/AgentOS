# 本地构建、SBOM、漏洞扫描；安装 syft/trivy 后可运行。
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts/security/scan-image.ps1

param(
    [string]$Image = "purchase-os:local",
    [string]$Sbom = "purchase-os.spdx.json"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root

docker build -t $Image .

if (-not (Get-Command syft -ErrorAction SilentlyContinue)) {
    throw "缺少 syft。安装后重新运行：https://github.com/anchore/syft"
}
syft $Image -o spdx-json > $Sbom
Write-Host "SBOM: $Sbom"

if (-not (Get-Command trivy -ErrorAction SilentlyContinue)) {
    throw "缺少 trivy。安装后重新运行：https://github.com/aquasecurity/trivy"
}
trivy image --severity HIGH,CRITICAL --exit-code 1 --ignore-unfixed $Image

if (Get-Command cosign -ErrorAction SilentlyContinue) {
    Write-Host "cosign 可用；签名需要已推送的 registry digest，不在本地脚本中自动签名。"
}
