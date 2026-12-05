"""工单 HTTP 路由别名：实际用例在 application.work_order。"""

from purchase_os.application.work_order import (
    start_work_order,
    submit_work_order_approval,
)

__all__ = ["start_work_order", "submit_work_order_approval"]
