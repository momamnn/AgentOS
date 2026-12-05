"""架构约束：tasks 只能依赖基础设施，业务流程绑定放在 runtime。"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TASKS = ROOT / "src" / "purchase_os" / "tasks"
RUNTIME = ROOT / "src" / "purchase_os" / "runtime"
API = ROOT / "src" / "purchase_os" / "api"
CONTRACT = ROOT / "src" / "purchase_os" / "contract"
ASSISTANT = ROOT / "src" / "purchase_os" / "assistant"
IDENTITY = ROOT / "src" / "purchase_os" / "identity"
LLM = ROOT / "src" / "purchase_os" / "llm"
BUSINESS = [
    ROOT / "src" / "purchase_os" / "assistant",
    ROOT / "src" / "purchase_os" / "procurement",
    ROOT / "src" / "purchase_os" / "work_orders",
]
FORBIDDEN = (
    "purchase_os.api",
    "purchase_os.assistant",
    "purchase_os.cli",
    "purchase_os.identity",
    "purchase_os.procurement",
    "purchase_os.work_orders",
)


class TasksPurityTests(unittest.TestCase):
    def test_tasks_do_not_import_business_packages(self) -> None:
        violations: list[str] = []
        for path in TASKS.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
                elif isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                for name in names:
                    if name in FORBIDDEN or name.startswith(tuple(f"{item}." for item in FORBIDDEN)):
                        violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_business_does_not_import_tasks(self) -> None:
        violations: list[str] = []
        for folder in BUSINESS:
            for path in folder.glob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    names: list[str] = []
                    if isinstance(node, ast.ImportFrom) and node.module:
                        names.append(node.module)
                    elif isinstance(node, ast.Import):
                        names.extend(alias.name for alias in node.names)
                    for name in names:
                        if name == "purchase_os.tasks" or name.startswith("purchase_os.tasks."):
                            violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_business_does_not_import_storage_implementations(self) -> None:
        forbidden = (
            "purchase_os.tasks",
            "purchase_os.persistence",
            "purchase_os.persistence.assistant_store",
        )
        violations: list[str] = []
        for folder in BUSINESS:
            for path in folder.glob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    names: list[str] = []
                    if isinstance(node, ast.ImportFrom) and node.module:
                        names.append(node.module)
                    elif isinstance(node, ast.Import):
                        names.extend(alias.name for alias in node.names)
                    for name in names:
                        if any(name == item or name.startswith(f"{item}.") for item in forbidden):
                            violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_contract_does_not_import_mcp_tools(self) -> None:
        violations: list[str] = []
        for path in CONTRACT.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
                elif isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                for name in names:
                    if name == "purchase_os.mcp_tools" or name.startswith("purchase_os.mcp_tools."):
                        violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_assistant_does_not_import_procurement(self) -> None:
        violations: list[str] = []
        for path in ASSISTANT.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
                elif isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                for name in names:
                    if name == "purchase_os.procurement" or name.startswith("purchase_os.procurement."):
                        violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_identity_does_not_import_paths(self) -> None:
        violations: list[str] = []
        for path in IDENTITY.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
                elif isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                for name in names:
                    if name == "purchase_os.paths" or name.startswith("purchase_os.paths."):
                        violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_llm_does_not_import_business(self) -> None:
        forbidden = (
            "purchase_os.assistant",
            "purchase_os.procurement",
            "purchase_os.work_orders",
            "purchase_os.application",
            "purchase_os.api",
        )
        violations: list[str] = []
        for path in LLM.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
                elif isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                for name in names:
                    if any(name == item or name.startswith(f"{item}.") for item in forbidden):
                        violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_api_only_uses_application(self) -> None:
        forbidden = (
            "purchase_os.tasks",
            "purchase_os.persistence",
            "purchase_os.persistence.assistant_store",
            "purchase_os.identity",
            "purchase_os.assistant",
            "purchase_os.procurement",
            "purchase_os.work_orders",
        )
        violations: list[str] = []
        for path in API.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
                elif isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                for name in names:
                    if any(name == item or name.startswith(f"{item}.") for item in forbidden):
                        violations.append(f"{path.name}:{node.lineno} -> {name}")
        self.assertEqual(violations, [])

    def test_composition_lives_in_runtime(self) -> None:
        self.assertFalse((TASKS / "flows.py").exists())
        self.assertFalse((TASKS / "serve.py").exists())
        self.assertTrue((RUNTIME / "task_flows.py").is_file())
        self.assertTrue((RUNTIME / "queue_worker.py").is_file())

    def test_no_generated_agently_in_source(self) -> None:
        found = [str(path) for path in (ROOT / "src").rglob(".agently")]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
