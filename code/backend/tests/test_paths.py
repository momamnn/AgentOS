"""运行路径优先级：显式 env → 源码 var → 安装用户目录。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os import paths  # noqa: E402
from purchase_os.settings import settings  # noqa: E402


class PathsTests(unittest.TestCase):
    def test_env_wins(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(
                os.environ,
                {"PURCHASE_OS_DATA_DIR": folder, "PURCHASE_OS_TASK_DB": ""},
            ):
                self.assertEqual(paths.data_dir(), Path(folder))
                self.assertEqual(paths.task_db(), Path(folder) / "tasks.sqlite3")

    def test_all_paths_follow_data_settings(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            env = {
                "PURCHASE_OS_DATA_DIR": folder,
                "PURCHASE_OS_TASK_DB": "",
                "PURCHASE_OS_NUMBER_DB": "",
                "PURCHASE_OS_USAGE_DB": "",
                "PURCHASE_OS_ASSISTANT_DIR": "",
                "PURCHASE_OS_ASSISTANT_QUEUE": "",
                "PURCHASE_OS_SNAPSHOT_DIR": "",
            }
            with patch.dict(os.environ, env):
                data = settings().data
                self.assertEqual(paths.data_dir(), data.dir)
                self.assertEqual(paths.task_db(), data.task_db)
                self.assertEqual(paths.number_db(), data.number_db)
                self.assertEqual(paths.usage_db(), data.usage_db)
                self.assertEqual(paths.assistant_dir(), data.assistant_dir)
                self.assertEqual(paths.assistant_queue(), data.assistant_queue)
                self.assertEqual(paths.snapshot_dir(), data.snapshot_dir)
                self.assertEqual(paths.users_file(), data.users_file)

    def test_source_tree_defaults_to_project_var(self) -> None:
        with patch.dict(os.environ, {"PURCHASE_OS_DATA_DIR": ""}):
            self.assertEqual(paths.data_dir(), ROOT.parent / "var")

    def test_installed_package_falls_back_to_user_data(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            env = {
                "PURCHASE_OS_DATA_DIR": "",
                "LOCALAPPDATA": folder,
                "APPDATA": folder,
            }
            with patch.dict(os.environ, env), patch(
                "purchase_os.settings._source_root", return_value=None
            ):
                self.assertEqual(paths.data_dir(), Path(folder) / "purchase-os")

    def test_knowledge_is_packaged(self) -> None:
        self.assertTrue(paths.knowledge_dir().is_dir())
        self.assertTrue(any(paths.knowledge_dir().rglob("*.md")))


if __name__ == "__main__":
    unittest.main()
