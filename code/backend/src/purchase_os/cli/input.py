"""从 samples 取得文件并读成 JSON。到这里为止都是输入，不进入业务对象。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
SAMPLES = Path(os.environ.get("PURCHASE_OS_EXAMPLES_DIR") or ROOT / "examples")
if not SAMPLES.is_dir():
    SAMPLES = Path.cwd() / "examples"


def list_sample_names() -> dict[str, list[str]]:
    """列出 samples 中的申请、授权范围、外部系统和补丁文件名。"""

    def names(folder: Path) -> list[str]:
        return sorted(path.stem for path in folder.glob("*.json"))

    return {
        "request": names(SAMPLES / "request"),
        "policy": names(SAMPLES / "policy_context"),
        "connector": names(SAMPLES / "connector"),
        "patch": names(SAMPLES),
        "work_order": names(SAMPLES / "work_order"),
    }


def _read_json(folder: Path, name: str) -> dict[str, Any]:
    path = folder / f"{name}.json"
    if not path.is_file():
        raise FileNotFoundError(f"找不到输入文件：{path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} 必须是 JSON 对象")
    return payload


def load_purchase(
    request_name: str = "normal",
    policy_name: str = "buyer-erp",
    connector_name: str = "default",
    patch_name: str = "motor42_valid_patch",
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """读出同一笔采购的申请、外部系统、授权范围和补丁。"""
    request = _read_json(SAMPLES / "request", request_name)
    connector = _read_json(SAMPLES / "connector", connector_name)
    policy = _read_json(SAMPLES / "policy_context", policy_name)
    if "tenant_id" not in policy:
        policy["tenant_id"] = request["tenant_id"]
    patch = _read_json(SAMPLES, patch_name)
    _ensure_same_purchase(request, patch)
    return request, connector, policy, patch


def _ensure_same_purchase(request: dict[str, Any], patch: dict[str, Any]) -> None:
    """申请和补丁的物料、供应商、数量、单价必须是同一笔。"""
    change = patch["proposed_change"]
    same = (
        change["material_id"] == request["material_id"]
        and change["supplier_id"] == request["supplier_id"]
        and change["quantity"] == request["quantity"]
        and float(change["unit_price"]) == float(request["unit_price"])
    )
    if not same:
        raise ValueError("samples 中的申请和补丁不是同一笔采购")


_PURCHASE_FIELDS = ("material_id", "supplier_id", "quantity", "unit_price")


def classify_task(payload: dict[str, Any]) -> str:
    """按业务字段判断任务。故障描述是设备工单，采购四字段是采购申请。"""
    if not isinstance(payload, dict):
        raise ValueError("任务输入必须是 JSON 对象")
    is_purchase = all(field in payload for field in _PURCHASE_FIELDS)
    is_work_order = "fault_description" in payload
    if is_purchase and is_work_order:
        raise ValueError("同一份 JSON 不能同时是采购申请和设备工单")
    if is_work_order:
        return "work_order"
    if is_purchase:
        return "purchase"
    raise ValueError("JSON 里没有采购申请字段，也没有故障描述")


def load_task(spec: str) -> dict[str, Any]:
    """读入一份申请或设备工单。同名文件同时存在时，必须带上 request/ 或 work_order/。"""
    raw = Path(spec)
    if raw.is_file():
        payload = json.loads(raw.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"{raw.name} 必须是 JSON 对象")
        return payload
    relative = spec.replace("\\", "/").removesuffix(".json")
    if "/" in relative:
        folder_name, name = relative.rsplit("/", 1)
        return _read_json(SAMPLES / folder_name, name)
    matches = [
        folder / f"{relative}.json"
        for folder in (SAMPLES / "request", SAMPLES / "work_order")
        if (folder / f"{relative}.json").is_file()
    ]
    if len(matches) > 1:
        raise ValueError(f"{relative} 同时存在于申请和设备工单，请写成 request/{relative} 或 work_order/{relative}")
    if len(matches) == 1:
        payload = json.loads(matches[0].read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"{matches[0].name} 必须是 JSON 对象")
        return payload
    raise FileNotFoundError(f"找不到任务文件：{spec}")


def load_purchase_companions(
    request: dict[str, Any],
    policy_name: str = "buyer-erp",
    connector_name: str = "default",
    patch_name: str = "motor42_valid_patch",
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """读出这张采购申请的授权范围、外部系统和补丁。"""
    print(f"request:{request}")
    print("*" * 100)
    print(f"policy_name:{policy_name}")
    print("*" * 100)
    print(f"connector_name:{connector_name}")
    print("*" * 100)
    print(f"patch_name:{patch_name}")
    print("*" * 100)
    connector = _read_json(SAMPLES / "connector", connector_name)
    print(f"connector:{connector}")
    print('*'*100)
    policy = _read_json(SAMPLES / "policy_context", policy_name)
    print(f"policy:{policy}")
    print('*'*100)
    if "tenant_id" not in policy:
        policy["tenant_id"] = request["tenant_id"]
    patch = _read_json(SAMPLES, patch_name)
    print(f"patch:{patch}")
    print('*'*100)
    _ensure_same_purchase(request, patch)
    return connector, policy, patch


def load_work_order(name: str = "normal") -> dict[str, Any]:
    """读出一张设备工单。文件里同时带故障描述和连接器开关。"""
    order = _read_json(SAMPLES / "work_order", name)
    if "fault_description" not in order:
        raise ValueError(f"{name} 缺少故障描述")
    return order


def load_all_work_orders() -> list[dict[str, Any]]:
    """读出全部设备工单。读文件失败的项只保留错误。"""
    loaded: list[dict[str, Any]] = []
    for name in list_sample_names()["work_order"]:
        item: dict[str, Any] = {"work_order": name}
        try:
            item["order"] = load_work_order(name)
        except (OSError, ValueError) as error:
            item["error"] = str(error)
        loaded.append(item)
    return loaded


def load_all() -> list[dict[str, Any]]:
    """读出 samples 中全部 JSON 组合。对不上的组合只保留错误，不进入业务。"""
    names = list_sample_names()
    loaded: list[dict[str, Any]] = []
    for request_name in names["request"]:
        for policy_name in names["policy"]:
            for connector_name in names["connector"]:
                for patch_name in names["patch"]:
                    item = {
                        "request": request_name,
                        "policy": policy_name,
                        "connector": connector_name,
                        "patch": patch_name,
                    }
                    try:
                        item["inputs"] = load_purchase(
                            request_name,
                            policy_name,
                            connector_name,
                            patch_name,
                        )
                    except ValueError as error:
                        item["error"] = str(error)
                    loaded.append(item)
    return loaded
