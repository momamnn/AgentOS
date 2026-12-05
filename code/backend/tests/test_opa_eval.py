"""OPA 可走本机服务，进程判定有超时，且不查找仓库外的可执行文件。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.connectors.errors import EnvironmentUnavailable  # noqa: E402
from purchase_os.policy_opa.opa_eval import evaluate_document, opa_executable  # noqa: E402


class _Response(io.BytesIO):
    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class OpaEvalTests(unittest.TestCase):
    def test_server_url_posts_the_procurement_document(self) -> None:
        body = json.dumps({"result": {"decision": "allow"}}).encode("utf-8")
        with (
            patch.dict("os.environ", {"OPA_URL": "http://127.0.0.1:8181/"}),
            patch("purchase_os.policy_opa.opa_eval.urllib.request.urlopen", return_value=_Response(body)) as opened,
        ):
            value = evaluate_document({"task": {"task_id": "task-1"}})
        self.assertEqual(value["decision"], "allow")
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8181/v1/data/agentos/procurement/result")
        self.assertEqual(json.loads(request.data.decode("utf-8"))["input"]["task"]["task_id"], "task-1")
        self.assertEqual(opened.call_args.kwargs["timeout"], 5.0)

    def test_server_outage_is_environment_unavailable(self) -> None:
        with (
            patch.dict("os.environ", {"OPA_URL": "http://127.0.0.1:8181"}),
            patch(
                "purchase_os.policy_opa.opa_eval.urllib.request.urlopen",
                side_effect=URLError("refused"),
            ),
        ):
            with self.assertRaises(EnvironmentUnavailable):
                evaluate_document({})

    def test_process_timeout_is_environment_unavailable(self) -> None:
        with (
            patch.dict("os.environ", {"OPA_URL": "", "OPA_TIMEOUT": "1"}),
            patch("purchase_os.policy_opa.opa_eval.opa_executable", return_value="opa"),
            patch(
                "purchase_os.policy_opa.opa_eval.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="opa", timeout=1),
            ),
        ):
            with self.assertRaises(EnvironmentUnavailable):
                evaluate_document({})

    def test_executable_search_stays_inside_this_package(self) -> None:
        def is_file(self: Path) -> bool:
            return "rewrite" in str(self)

        with (
            patch("purchase_os.policy_opa.opa_eval.shutil.which", return_value=None),
            patch("purchase_os.policy_opa.opa_eval.Path.is_file", is_file),
        ):
            with self.assertRaises(EnvironmentUnavailable):
                opa_executable()


if __name__ == "__main__":
    unittest.main()
