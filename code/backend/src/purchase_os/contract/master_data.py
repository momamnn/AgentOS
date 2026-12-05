"""采购主数据。"""

from __future__ import annotations


def material_supplier_bindings() -> list[dict[str, str]]:
    """当前采购主数据。物料编码、名称和供应商成对绑定，不在这里拆开。"""
    return [
        {
            "material_id": "MOTOR-42",
            "name": "主轴电机",
            "supplier_id": "SUP-ACME",
            "supplier_name": "艾克美",
        },
        {
            "material_id": "SP-FAN-09",
            "name": "主轴冷却风扇",
            "supplier_id": "SUP-BREEZE",
            "supplier_name": "北衡风机",
        },
        {
            "material_id": "SP-COOL-17",
            "name": "冷却泵",
            "supplier_id": "SUP-FLOW",
            "supplier_name": "澄流泵业",
        },
        {
            "material_id": "FLT-22",
            "name": "冷却过滤器",
            "supplier_id": "SUP-FLOW",
            "supplier_name": "澄流泵业",
        },
        {
            "material_id": "CTRL-900",
            "name": "控制器",
            "supplier_id": "SUP-HEX",
            "supplier_name": "衡控电子",
        },
    ]
