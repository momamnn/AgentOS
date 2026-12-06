"""跨平台测试入口：起隔离 MCP，跑 unittest，收尾清理。

不经过子进程捕获 stdout/stderr，避免受限环境把管道当成权限问题。
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
SRC = BACKEND / "src"
TMP = ROOT / ".tmp-test" / "tmp"
MCP_DATA = ROOT / ".tmp-test" / "mcp-data"
PORT = 8766

TMP.mkdir(parents=True, exist_ok=True)
MCP_DATA.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(TMP)


def _mkdtemp(suffix: str = "", prefix: str = "tmp", dir: str | None = None) -> str:
    """在受限环境里显式创建临时目录，避开系统临时目录的权限限制。"""
    base = Path(dir or tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    while True:
        path = base / f"{prefix}{uuid.uuid4().hex[:10]}{suffix}"
        try:
            path.mkdir()
        except FileExistsError:
            continue
        return str(path)


tempfile.mkdtemp = _mkdtemp
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(BACKEND))


def wait_port(proc: subprocess.Popen, seconds: float = 30.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("MCP 提前退出")
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=1):
                return
        except OSError:
            time.sleep(0.3)
    raise RuntimeError(f"MCP 在 {seconds}s 内没有监听 127.0.0.1:{PORT}")


def main() -> int:
    env = os.environ.copy()
    env["AGENTOS_MCP_PORT"] = str(PORT)
    env["PURCHASE_OS_DATA_DIR"] = str(MCP_DATA)
    env["PURCHASE_OS_APPROVAL_SECRET"] = "test-only-approval-secret"
    env["PURCHASE_OS_SECRETS_DISABLE"] = "1"
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    os.environ["AGENTOS_MCP_PORT"] = str(PORT)
    os.environ["PURCHASE_OS_APPROVAL_SECRET"] = "test-only-approval-secret"
    os.environ["PURCHASE_OS_SECRETS_DISABLE"] = "1"
    mcp = subprocess.Popen(
        [sys.executable, "-m", "purchase_os.mcp_tools.server"],
        cwd=str(ROOT),
        env=env,
        stdout=None,
        stderr=None,
    )
    try:
        wait_port(mcp)
        loader = unittest.TestLoader()
        suite = loader.discover(str(BACKEND / "tests"), top_level_dir=str(BACKEND))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    finally:
        # 必须 wait 回收；否则 Windows 上子进程的退出状态会留给调用方，
        # 测试成功也可能表现为非零退出码。
        if mcp.poll() is None:
            mcp.terminate()
        try:
            mcp.wait(timeout=10)
        except subprocess.TimeoutExpired:
            mcp.kill()
            mcp.wait(timeout=5)
        shutil.rmtree(TMP, ignore_errors=True)
        shutil.rmtree(MCP_DATA, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
