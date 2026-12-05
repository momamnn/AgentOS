"""调用本机 OPA，对 policy/procurement.rego 求值。

设置 OPA_URL 时请求已启动的 opa run --server。否则调用 opa eval，并受 OPA_TIMEOUT 限制。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from purchase_os.connectors.errors import EnvironmentUnavailable
from purchase_os.settings import settings


ROOT = Path(__file__).resolve().parent
POLICY = ROOT / "policy" / "procurement.rego"
_MISSING = "未找到 opa。请安装 OPA 1.x 并加入 PATH，把 opa.exe 放到 policy_opa/.tools/，或设置 OPA_URL。"


def opa_server_url() -> str | None:
    """已启动的 OPA 服务根地址。未设置时改用本机 opa eval。"""
    value = settings().opa.url
    return value.rstrip("/") if value else None


def opa_timeout_seconds() -> float:
    """单次判定最长等待秒数；由配置层校验正数。"""
    return settings().opa.timeout_seconds


def opa_executable() -> str:
    """优先使用 PATH，其次使用本目录 .tools/opa.exe。"""
    found = shutil.which("opa")
    if found:
        return found
    local = ROOT / ".tools" / "opa.exe"
    if local.is_file():
        return str(local)
    raise EnvironmentUnavailable(_MISSING)


def evaluate_document(document: dict[str, Any]) -> dict[str, Any]:
    """把采购输入送给 OPA，取回唯一结论。"""
    value = evaluate_policy(POLICY, "data.agentos.procurement.result", document)
    if not isinstance(value, dict):
        raise RuntimeError("OPA 没有返回采购结论")
    return value


def evaluate_policy(policy: Path, query: str, document: dict[str, Any], failure: str = "OPA 评估失败") -> Any:
    """按查询求值。OPA_URL 走数据接口，否则在超时内启动一次 opa eval。"""
    if opa_server_url():
        return _evaluate_http(query, document, failure)
    return _evaluate_process(policy, query, document, failure)


def _evaluate_http(query: str, document: dict[str, Any], failure: str) -> Any:
    base = opa_server_url() or ""
    path = query.removeprefix("data.").replace(".", "/")
    url = f"{base}/v1/data/{path}"
    body = json.dumps({"input": document}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=opa_timeout_seconds()) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"{failure}：{detail}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise EnvironmentUnavailable(f"连不上 OPA 服务 {base}。") from exc
    if not isinstance(payload, dict) or "result" not in payload:
        raise RuntimeError("OPA 没有返回采购结论")
    return payload["result"]


def _evaluate_process(policy: Path, query: str, document: dict[str, Any], failure: str) -> Any:
    try:
        completed = subprocess.run(
            [
                opa_executable(),
                "eval",
                "--format",
                "json",
                "--stdin-input",
                "--data",
                str(policy),
                query,
            ],
            input=json.dumps(document, ensure_ascii=False),
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
            timeout=opa_timeout_seconds(),
        )
    except FileNotFoundError as exc:
        raise EnvironmentUnavailable(_MISSING) from exc
    except subprocess.TimeoutExpired as exc:
        raise EnvironmentUnavailable("OPA 判定超时。") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"{failure}：{detail}")
    payload = json.loads(completed.stdout)
    value = payload["result"][0]["expressions"][0]["value"]
    return value
