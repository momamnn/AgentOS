---
doc_id: bom-eq1001
version: v17
doc_type: bom
product_model: HY-CNC-900
permission_tags: service, spares
source_uri: bom://HY-CNC-900/v17
---

# HY-CNC-900 关键件 BOM

本清单是 HY-CNC-900 的 BOM v17，只覆盖主轴冷却和主轴驱动。领料时同时核对备件号、图号和 BOM 节点，避免发到总装 A 线以外的机型。

## 主轴冷却风扇

For HY-CNC-900 spindle cooling faults, preferred spare parts are SP-FAN-09 and SP-COOL-17. High-value controller replacement requires service manager confirmation.

主轴冷却风扇备件号 SP-FAN-09，单台用量 1。图号：DRW-900-SP-04，BOM节点：spindle-cooling。安装时风向必须吹向主轴箱散热片。旧件 FAN-OLD-03 禁止再入库。

## 冷却泵与过滤器

冷却泵备件号 SP-COOL-17，单台用量 1，额定流量 12 L/min。图号：DRW-900-SP-04，BOM节点：spindle-cooling。过滤器备件号 FLT-22，与冷却泵成套更换时先排空冷却液 HY-Cool-4。

## 主轴电机

主轴电机物料号 MOTOR-42，单台用量 1。图号：DRW-900-MT-01，BOM节点：spindle-drive。该件为高价值件。现场库不备周转件，采购单价超过预算时走采购异常流程，不在维修工单里直接替换。

## 控制器

控制器备件号 CTRL-900，单台用量 1。图号：DRW-900-CT-02，BOM节点：controller。只有服务经理书面确认后，备件库才能发出。报警 E42 的首选动作不是领取本件。
