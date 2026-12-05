"""文件系统加固测试：路径、符号链接、大小和租户目录。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.persistence.file_snapshot import (  # noqa: E402
    FileSnapshotStore,
    write_record_path,
)
from purchase_os.persistence.safe_fs import (  # noqa: E402
    FilesystemError,
    ensure_path,
    read_json,
    write_json_atomic,
    write_json_exclusive,
)


class SafeFilesystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_write_and_read_inside_root(self) -> None:
        path = ensure_path(self.root, self.root / "tenant" / "record.json")
        write_json_atomic(path, {"ok": True}, root=self.root, max_bytes=1024)
        self.assertEqual(read_json(path, root=self.root, max_bytes=1024), {"ok": True})

    def test_path_traversal_is_rejected(self) -> None:
        with self.assertRaises(FilesystemError):
            ensure_path(self.root, self.root / ".." / "outside.json")

    def test_size_limit_is_enforced(self) -> None:
        path = self.root / "large.json"
        with self.assertRaises(FilesystemError):
            write_json_atomic(
                path,
                {"value": "x" * 2048},
                root=self.root,
                max_bytes=128,
            )

    def test_symlink_target_is_rejected(self) -> None:
        outside = Path(self.tmp.name) / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        link = self.root / "link.json"
        try:
            os.symlink(outside, link)
        except OSError:
            self.skipTest("当前环境不允许创建符号链接")
        with self.assertRaises(FilesystemError):
            write_json_atomic(link, {"ok": True}, root=self.root, max_bytes=1024)

    def test_exclusive_write_and_tenant_directory(self) -> None:
        path = write_record_path("same-key", self.root, "admin")
        self.assertEqual(path.parent.name, "admin")
        self.assertTrue(
            write_json_exclusive(path, {"created": True}, root=self.root, max_bytes=1024)
        )
        self.assertFalse(
            write_json_exclusive(path, {"created": True}, root=self.root, max_bytes=1024)
        )

    def test_waiting_records_are_scoped_by_tenant(self) -> None:
        store = FileSnapshotStore(self.root / "snapshots-root")
        path = store.write_waiting(
            "task-1",
            {"task_id": "task-1", "tenant_id": "admin", "kind": "purchase"},
        )
        self.assertEqual(path.parent.name, "admin")
        self.assertEqual(len(store.list_waiting(None, "admin")), 1)


if __name__ == "__main__":
    unittest.main()
