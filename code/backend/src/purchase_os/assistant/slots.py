"""宿主槽位。只接受当前采购契约里的物料、供应商、数量和单价。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from purchase_os.contract.master_data import material_supplier_bindings


SLOT_KEYS = ("material_id", "supplier_id", "quantity", "unit_price")
FIELD_LABELS = {
    "material_id": "物料编码",
    "supplier_id": "供应商编码",
    "quantity": "数量",
    "unit_price": "单价",
}


@dataclass(slots=True)
class Slots:
    """已经接受的四项。未接受的保持空。"""

    material_id: str | None = None
    supplier_id: str | None = None
    quantity: int | None = None
    unit_price: float | None = None

    def snapshot(self) -> tuple[Any, ...]:
        return (self.material_id, self.supplier_id, self.quantity, self.unit_price)

    def as_dict(self) -> dict[str, Any]:
        return {
            "material_id": self.material_id,
            "supplier_id": self.supplier_id,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
        }

    def missing(self, keys: tuple[str, ...] = SLOT_KEYS) -> list[str]:
        missed = []
        for key in keys:
            if getattr(self, key) is None:
                missed.append(key)
        return missed


def apply_updates(
    slots: Slots,
    updates: dict[str, Any] | None,
    *,
    fill_bound_supplier: bool = True,
) -> tuple[Slots, list[str]]:
    """收下合法更新。非法值不写入，并返回要告诉用户的原因。

    ``fill_bound_supplier`` 只在采购收集时为真：只报物料就按绑定补供应商。
    查询不补，合同查询要用户自己给出供应商。
    """
    current = Slots(
        material_id=slots.material_id,
        supplier_id=slots.supplier_id,
        quantity=slots.quantity,
        unit_price=slots.unit_price,
    )
    notes: list[str] = []
    data = updates if isinstance(updates, dict) else {}
    named_material = "material_id" in data
    named_supplier = "supplier_id" in data
    material = _text(data.get("material_id")) if named_material else ""
    supplier = _text(data.get("supplier_id")) if named_supplier else ""
    if named_material and named_supplier and material and supplier:
        if _catalog_pair(material, supplier):
            current.material_id = material
            current.supplier_id = supplier
        else:
            notes.append(_pair_refusal(material, supplier))
    elif named_material and material:
        _accept_material(current, material, notes, fill_bound_supplier=fill_bound_supplier)
    elif named_supplier and supplier:
        _accept_supplier(current, supplier, notes)
    if "quantity" in data:
        quantity = _integer(data.get("quantity"))
        if quantity is not None and 0 < quantity <= 100:
            current.quantity = quantity
        elif data.get("quantity") not in (None, ""):
            notes.append("数量需要是 1 到 100 的整数")
    if "unit_price" in data:
        price = _number(data.get("unit_price"))
        if price is not None and price > 0:
            current.unit_price = price
        elif data.get("unit_price") not in (None, ""):
            notes.append("单价需要大于 0")
    if (
        current.quantity is not None
        and current.unit_price is not None
        and current.quantity * current.unit_price > 30000
    ):
        notes.append("数量乘单价不能超过 30000")
        current.quantity = slots.quantity
        current.unit_price = slots.unit_price
    return current, notes


def apply_form_updates(slots: Slots, updates: dict[str, Any] | None) -> tuple[Slots, list[str]]:
    """从查询结果或表格写入。物料和供应商必须是已绑定的一对。"""
    data = updates if isinstance(updates, dict) else {}
    current = Slots(
        material_id=slots.material_id,
        supplier_id=slots.supplier_id,
        quantity=slots.quantity,
        unit_price=slots.unit_price,
    )
    notes: list[str] = []
    if "material_id" in data or "supplier_id" in data:
        material = _text(data.get("material_id"))
        supplier = _text(data.get("supplier_id"))
        if _catalog_pair(material, supplier):
            current.material_id = material
            current.supplier_id = supplier
        elif material or supplier:
            notes.append("请从查询结果里选择已绑定的物料和供应商")
    numeric = {key: data[key] for key in ("quantity", "unit_price") if key in data}
    if numeric:
        current, price_notes = apply_updates(current, numeric)
        notes.extend(price_notes)
    return current, notes


def _binding_of(material: str) -> dict[str, str] | None:
    """一件物料当前只绑定一个供应商。"""
    for item in material_supplier_bindings():
        if item.get("material_id") == material:
            return item
    return None


def _supplier_label(item: dict[str, str]) -> str:
    name = str(item.get("supplier_name") or "").strip()
    code = str(item.get("supplier_id") or "").strip()
    return f"{name} {code}".strip()


def _pair_refusal(material: str, supplier: str) -> str:
    """说清这件物料绑定的是谁，以及用户要的供应商为什么不能写进去。"""
    item = _binding_of(material)
    if item is None:
        return f"物料 {material} 不在可采购的绑定表里，不能和供应商 {supplier} 一起填写。"
    bound = _supplier_label(item)
    title = str(item.get("name") or material)
    return (
        f"物料 {title} {material} 绑定的供应商是 {bound}，不能改成 {supplier}。"
        "请改供应商，或在查询结果里点这一行。"
    )


def _accept_material(
    current: Slots,
    material: str,
    notes: list[str],
    *,
    fill_bound_supplier: bool = True,
) -> None:
    """只说了物料时收下物料。采购会按绑定补上供应商，查询不补。"""
    item = _binding_of(material)
    if item is None:
        notes.append(f"物料 {material} 不在可采购的绑定表里。")
        return
    bound = str(item.get("supplier_id") or "")
    if current.supplier_id and current.supplier_id != bound:
        notes.append(_pair_refusal(material, current.supplier_id))
        return
    current.material_id = material
    if fill_bound_supplier and not current.supplier_id:
        current.supplier_id = bound
        title = str(item.get("name") or material)
        notes.append(f"已填入物料 {title} {material}，按绑定填入供应商 {_supplier_label(item)}。")


def _accept_supplier(current: Slots, supplier: str, notes: list[str]) -> None:
    """已经有物料时，供应商必须和它绑定。没有物料时先不单独写入。"""
    if not current.material_id:
        notes.append(f"供应商 {supplier} 需要和物料一起确定，请先说明物料或在查询结果里点选。")
        return
    if _catalog_pair(current.material_id, supplier):
        current.supplier_id = supplier
        return
    notes.append(_pair_refusal(current.material_id, supplier))


def _known_material(material: str) -> bool:
    return any(item.get("material_id") == material for item in material_supplier_bindings())


def _known_supplier(supplier: str) -> bool:
    return any(item.get("supplier_id") == supplier for item in material_supplier_bindings())


def _catalog_pair(material: str, supplier: str) -> bool:
    """查询表里的物料编码和供应商编码是否绑在一起。"""
    if not material or not supplier:
        return False
    return any(
        item.get("material_id") == material and item.get("supplier_id") == supplier
        for item in material_supplier_bindings()
    )


def missing_labels(keys: list[str]) -> str:
    """把仍缺的字段名接成一句固定追问。"""
    names = [FIELD_LABELS[key] for key in keys if key in FIELD_LABELS]
    if not names:
        return ""
    return "还缺：" + "、".join(names)


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _integer(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None
