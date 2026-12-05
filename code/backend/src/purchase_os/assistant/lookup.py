"""库存、合同、预算和物料供应商绑定的只读查询。结果只用于答复，不写入采购 JSON。"""

from __future__ import annotations

import inspect
from typing import Any

from purchase_os.connectors.controls import ScenarioControls

from purchase_os.assistant.slots import Slots


QUERY_FIELDS = {
    "inventory": ("material_id",),
    "contract": ("material_id", "supplier_id"),
    "budget": ("material_id", "unit_price"),
}


def missing_query_fields(kind: str, slots: Slots) -> list[str]:
    """某种查询还缺哪些已接受字段。"""
    return slots.missing(QUERY_FIELDS[kind])


async def lookup_material_suppliers(connector: Any, *, tenant_id: str) -> dict[str, Any]:
    """取出物料编码、名称和绑定供应商。不要求采购槽位已经填好。"""
    raw = await _call(connector, "query_material_suppliers", {"tenant_id": tenant_id})
    items: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw.get("items") or []:
        if not isinstance(item, dict):
            continue
        material = str(item.get("material_id") or "").strip()
        supplier = str(item.get("supplier_id") or "").strip()
        if not material or not supplier:
            continue
        key = (material, supplier)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "material_id": material,
                "name": str(item.get("name") or "").strip(),
                "supplier_id": supplier,
                "supplier_name": str(item.get("supplier_name") or "").strip(),
            }
        )
    return {
        "items": items,
        "display_summary": f"找到 {len(items)} 个物料/供应商绑定。",
        "decision_facts": {"count": len(items), "items": items},
    }


async def run_lookup(
    kind: str,
    slots: Slots,
    connector: Any,
    *,
    tenant_id: str,
) -> dict[str, Any]:
    """调用一个现有只读工具，并只摘设计里允许展示的字段。"""
    request = _tool_request(kind, slots, tenant_id)
    if kind == "inventory":
        raw = await _call(connector, "query_inventory", request)
        return _inventory_view(str(slots.material_id), raw)
    if kind == "contract":
        raw = await _call(connector, "retrieve_contract", request)
        return _contract_view(slots, raw)
    if kind == "budget":
        raw = await _call(connector, "check_budget", request)
        return _budget_view(raw)
    raise ValueError("未知查询种类")


def _tool_request(kind: str, slots: Slots, tenant_id: str) -> dict[str, Any]:
    """预算工具需要数量。用户没说时只为这次调用填 1，不回写槽位。"""
    quantity = slots.quantity if slots.quantity is not None else 1
    return {
        "request_id": "query",
        "material_id": slots.material_id or "",
        "supplier_id": slots.supplier_id or "",
        "quantity": quantity if kind == "budget" else (slots.quantity or 1),
        "unit_price": float(slots.unit_price or 0),
        "tenant_id": tenant_id,
    }


async def _call(connector: Any, name: str, request: dict[str, Any]) -> dict[str, Any]:
    """同步连接器和 MCP 客户端都可调用。不传入实验开关。"""
    method = getattr(connector, name)
    try:
        result = method(request)
    except TypeError:
        result = method(request, ScenarioControls())
    if inspect.isawaitable(result):
        result = await result
    return result if isinstance(result, dict) else {}


def _inventory_view(material_id: str, raw: dict[str, Any]) -> dict[str, Any]:
    if raw.get("missing") or "available" not in raw:
        reply = f"物料 {material_id} 未查到可用量。"
        return {
            "kind": "inventory",
            "material_id": material_id,
            "missing": True,
            "reply": reply,
            "display_summary": reply,
            "decision_facts": {"material_id": material_id, "missing": True},
        }
    available = raw.get("available")
    reorder = raw.get("reorder_point")
    reply = f"物料 {material_id} 可用量 {available}，最低库存量 {reorder}。"
    return {
        "kind": "inventory",
        "material_id": material_id,
        "available": available,
        "reorder_point": reorder,
        "reply": reply,
        "display_summary": reply,
        "decision_facts": {
            "material_id": material_id,
            "missing": False,
            "available": available,
            "reorder_point": reorder,
        },
    }


def _contract_view(slots: Slots, raw: dict[str, Any]) -> dict[str, Any]:
    summary = str(raw.get("summary") or "")
    uri = str(raw.get("uri") or "")
    reply = f"{summary} 地址 {uri}".strip()
    return {
        "kind": "contract",
        "material_id": slots.material_id,
        "supplier_id": slots.supplier_id,
        "summary": summary,
        "uri": uri,
        "reply": reply,
        "display_summary": reply,
        "decision_facts": {
            "material_id": slots.material_id,
            "supplier_id": slots.supplier_id,
            "summary": summary,
            "uri": uri,
        },
    }


def _budget_view(raw: dict[str, Any]) -> dict[str, Any]:
    unit_price = raw.get("unit_price")
    budget_price = raw.get("budget_price")
    over_budget = bool(raw.get("over_budget"))
    relation = "超过预算" if over_budget else "未超过预算"
    reply = f"申请单价 {unit_price}，预算单价 {budget_price}，{relation}。"
    return {
        "kind": "budget",
        "material_id": raw.get("material_id"),
        "unit_price": unit_price,
        "budget_price": budget_price,
        "over_budget": over_budget,
        "reply": reply,
        "display_summary": reply,
        "decision_facts": {
            "material_id": raw.get("material_id"),
            "unit_price": unit_price,
            "budget_price": budget_price,
            "over_budget": over_budget,
        },
    }
