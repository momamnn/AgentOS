"""补丁契约模块：结构校验、语义校验和提升为 BusinessPatch。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.contract.contracts import build_validation_result  # noqa: E402
from purchase_os.contract.promote import promote_business_patch  # noqa: E402


def load_patch(name: str) -> dict:
    return json.loads((ROOT.parent / "examples" / name).read_text(encoding="utf-8"))


class ContractTests(unittest.TestCase):
    def test_valid_patch_can_be_promoted(self) -> None:
        patch = load_patch("motor42_valid_patch.json")
        result = build_validation_result(patch)
        promoted = promote_business_patch(patch)
        self.assertEqual(result["status"], "semantic_valid")
        self.assertEqual(promoted.status, "draft")
        self.assertEqual(promoted.evidence_refs, [])

    def test_shape_error_stops_before_semantics(self) -> None:
        result = build_validation_result(load_patch("motor42_invalid_patch.json"))
        self.assertEqual(result["status"], "invalid")
        self.assertTrue(result["errors"])

    def test_bound_catalog_pair_is_accepted(self) -> None:
        patch = load_patch("motor42_valid_patch.json")
        change = dict(patch["proposed_change"])
        change["material_id"] = "SP-FAN-09"
        change["supplier_id"] = "SUP-BREEZE"
        patch["proposed_change"] = change
        result = build_validation_result(patch)
        self.assertEqual(result["status"], "semantic_valid")

    def test_unbound_pair_is_rejected(self) -> None:
        patch = load_patch("motor42_valid_patch.json")
        change = dict(patch["proposed_change"])
        change["material_id"] = "MOTOR-42"
        change["supplier_id"] = "SUP-BREEZE"
        patch["proposed_change"] = change
        result = build_validation_result(patch)
        self.assertEqual(result["status"], "semantic_invalid")

    def test_semantic_error_keeps_the_patch_out_of_business_objects(self) -> None:
        result = build_validation_result(load_patch("motor42_semantic_invalid_patch.json"))
        self.assertEqual(result["status"], "semantic_invalid")
        self.assertTrue(result["issues"])


if __name__ == "__main__":
    unittest.main()
