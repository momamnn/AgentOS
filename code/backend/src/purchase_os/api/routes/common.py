"""HTTP 路由共用参数；任务用例在 application.tasks。"""

from purchase_os.application.tasks import cancel_task, owned

__all__ = ["cancel_task", "owned", "query_value"]


def query_value(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name) or []
    text = values[0].strip() if values else ""
    return text or None
