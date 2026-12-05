"""连接器失败。retryable 只表示调用方可以按策略重试，不代表已经重试。"""

from __future__ import annotations


class ConnectorError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool, error_type: str) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.error_type = error_type


class EnvironmentUnavailable(RuntimeError):
    """MCP 或 OPA 暂时不可用。任务应放回队列，不能记成业务失败。"""


ERROR_TEXT = {
    "timeout": "外部系统超时",
    "conflict": "单据冲突，已有相同幂等键的单据",
    "approval_missing": "缺少审批令牌",
    "external_system_error": "外部系统拒绝写入",
    "tool_error": "外部工具返回异常",
    "permission_denied": "无权访问该数据",
}


def error_text(code: str | None, fallback: str) -> str:
    """把错误类型翻成一句给人看的话。未登记的类型原样返回。"""
    key = str(code or "").strip()
    if not key:
        return fallback
    return ERROR_TEXT.get(key, key)
