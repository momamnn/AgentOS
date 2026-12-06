"""测试包。导入时把测试整条链路的数据放到进程级临时目录。

导入本包时设置这些环境变量；已经由外部设置过的值保持不变：

- ``PURCHASE_OS_TASK_DB``：任务库。
- ``PURCHASE_OS_NUMBER_DB``：申请号和工单号库。
- ``PURCHASE_OS_SNAPSHOT_DIR``：暂停现场和等待索引。
- ``PURCHASE_OS_DATA_DIR``：账号、回写/超时/反馈账本。
- ``PURCHASE_OS_USAGE_DB``：模型用量与费用库。
- ``PURCHASE_OS_ASSISTANT_DIR``：助手任务和幂等记录的落盘目录。

四个都隔离之后，测试不再读写仓库里的 ``var/`` 和 ``var/tasks.sqlite3``，
也不会清掉单独启动的 MCP 服务那本账。代价是 MCP 的账本在测试之间保留，同一笔业务键
会命中重放；相关断言按“重放也合法”写。

``python -m unittest tests.test_x``、``discover -s tests -t .`` 和
``python -m unittest discover`` 都会先导入本包。直接 ``discover -s tests``
（不带 ``-t``）按顶层模块导入，不会导入本包，请改用 README 里的命令。
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
_SRC = _BACKEND / "src"
for entry in (str(_SRC), str(_BACKEND)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

_RUNTIME = tempfile.mkdtemp(prefix="purchase-os-tests-")
atexit.register(shutil.rmtree, _RUNTIME, True)
os.environ.setdefault("PURCHASE_OS_DATA_DIR", os.path.join(_RUNTIME, "data"))
os.environ.setdefault("PURCHASE_OS_TASK_DB", os.path.join(_RUNTIME, "tasks.sqlite3"))
os.environ.setdefault("PURCHASE_OS_NUMBER_DB", os.path.join(_RUNTIME, "document_numbers.sqlite3"))
os.environ.setdefault("PURCHASE_OS_SNAPSHOT_DIR", os.path.join(_RUNTIME, "memory_store"))
os.environ.setdefault("PURCHASE_OS_USAGE_DB", os.path.join(_RUNTIME, "llm_usage.sqlite3"))
os.environ.setdefault("PURCHASE_OS_ASSISTANT_DIR", os.path.join(_RUNTIME, "assistant"))
# 测试不读取开发机上游的 .env.secrets，避免误用真实密钥。
os.environ.setdefault("PURCHASE_OS_SECRETS_DISABLE", "1")

# settings() 现在是启动快照；每个测试前清空缓存，避免 patch.dict 的环境残留。
_original_test_run = unittest.TestCase.run


def _run_with_clean_settings(self, result=None):
    from purchase_os.settings import set_settings

    set_settings(None)
    return _original_test_run(self, result)


unittest.TestCase.run = _run_with_clean_settings
