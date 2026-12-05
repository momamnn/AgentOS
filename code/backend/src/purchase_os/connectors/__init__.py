"""外部系统调用面。

正式采购和工单通过 mcp_tools.scripted_suite.ScriptedConnectorSuite 访问后台服务里的模拟系统。
不启动 MCP 时，编排使用 LocalConnectorSuite。
样例开关在 ScenarioControls。连接失败用 ConnectorError。
"""

from purchase_os.connectors.controls import ScenarioControls
from purchase_os.connectors.errors import ConnectorError
from purchase_os.connectors.local_suite import LocalConnectorSuite

__all__ = ["ConnectorError", "LocalConnectorSuite", "ScenarioControls"]
