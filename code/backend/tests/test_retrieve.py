"""登录租户是用户名时，角色标签仍能检索到文稿。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.rag.corpus import load_material_chunks  # noqa: E402
from purchase_os.rag.retrieve import retrieve_allowed_chunks  # noqa: E402


class RetrieveTests(unittest.TestCase):
    def test_login_tenant_can_read_role_documents(self) -> None:
        chunks = load_material_chunks()
        self.assertTrue(chunks)
        purchase = retrieve_allowed_chunks(chunks, "MOTOR-42", ["procurement", "admin"])
        self.assertTrue(any(item["uri"].startswith("procure://MOTOR-42/") for item in purchase))
        manuals = retrieve_allowed_chunks(chunks, "E42", ["service", "spares", "admin"])
        self.assertTrue(any(item["uri"].startswith("manual://HY-CNC-900/") for item in manuals))
        self.assertEqual(retrieve_allowed_chunks(chunks, "E42", ["procurement", "admin"]), [])
        self.assertEqual(retrieve_allowed_chunks(chunks, "MOTOR-42", ["admin"]), [])


if __name__ == "__main__":
    unittest.main()
