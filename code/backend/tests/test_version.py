"""版本号一致性测试。"""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

from purchase_os import __version__


class VersionTest(unittest.TestCase):
    def test_matches_pyproject(self) -> None:
        backend = Path(__file__).resolve().parents[1]
        data = tomllib.loads((backend / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(__version__, data["project"]["version"])

    def test_semver_shape(self) -> None:
        parts = __version__.split(".")
        self.assertEqual(3, len(parts))
        self.assertTrue(all(part.isdigit() for part in parts), __version__)
