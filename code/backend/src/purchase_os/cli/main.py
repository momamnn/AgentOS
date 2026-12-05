"""运行 samples 中的一份任务。申请和设备工单共用入口，按字段区分。"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from purchase_os.cli.input import (
    classify_task,
    load_all,
    load_all_work_orders,
    load_purchase_companions,
    load_task,
)
from purchase_os.procurement.service import run_all_purchases, run_purchase
from purchase_os.work_orders.service import run_all_work_orders, run_work_order


def main() -> None:
    parser = argparse.ArgumentParser(description="按 JSON 字段运行采购申请或设备工单")
    parser.add_argument(
        "--input",
        default="request/normal",
        help="一份申请或设备工单。同名时写成 request/名称 或 work_order/名称",
    )
    parser.add_argument("--policy", help="采购配套的授权范围，默认 buyer-erp")
    parser.add_argument("--connector", help="采购配套的外部系统，默认 default")
    parser.add_argument("--patch", help="采购配套的补丁，默认 motor42_valid_patch")
    parser.add_argument("--user", default="admin", help="调用用户，默认 admin。不做登录")
    parser.add_argument("--all", action="store_true", help="运行全部采购组合和全部设备工单")
    args = parser.parse_args()
    print(f"args:{args}")
    print("*" * 100)
    
    if args.all:
        payload = {
            "purchase": asyncio.run(run_all_purchases(load_all())),
            "work_order": asyncio.run(run_all_work_orders(load_all_work_orders())),
        }
    else:
        task = load_task(args.input)
        print(f"task:{task}")
        kind = classify_task(task)
        print(f"kind:{kind}")
        print("*" * 100)
        
        if kind == "work_order":
            if args.policy or args.connector or args.patch:
                parser.error("设备工单不使用 --policy、--connector、--patch")
            payload = asyncio.run(run_work_order(task, user_id=args.user))
        else:
            connector, policy, patch = load_purchase_companions(
                task,
                args.policy or "buyer-erp",
                args.connector or "default",
                args.patch or "motor42_valid_patch",
            )
            payload = asyncio.run(run_purchase(task, connector, policy, patch, user_id=args.user))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    


if __name__ == "__main__":
    main()
