"""生成版本基线的清单与 manifest。

输出：

- ``versions/v<version>/INVENTORY.md``：包、源文件、测试、工具、API、环境变量清单。
- ``versions/v<version>/manifest.json``：计数、校验和、Python 版本。

只读取工作区，不修改业务代码。用法::

    python scripts/dev/version_manifest.py
"""

from __future__ import annotations

import ast
import hashlib
import json
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "code" / "backend"
SRC = BACKEND / "src" / "purchase_os"
TESTS = BACKEND / "tests"
PYPROJECT = BACKEND / "pyproject.toml"
REQUIREMENTS = BACKEND / "requirements.lock"
VERSIONS = ROOT / "versions"
TOOLS_YAML = SRC / "tools" / "catalog" / "tools.yaml"

_EXCLUDED = {"__pycache__", ".tmp-test", ".tmp-wheel", ".tmp-pip", "修改记录", ".var-backup"}
_TEST_METHOD = re.compile(r"^\s+def test_\w+", re.MULTILINE)
_API_PATH = re.compile(r'"(/api/[^"]*)"')
_ENV_NAME = re.compile(r"\b(?:PURCHASE_OS|AGENTOS|ASSISTANT|OPA)_[A-Z0-9_]+\b")


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iter_files(root: Path, pattern: str = "*") -> list[Path]:
    found = []
    for path in sorted(root.rglob(pattern)):
        if not path.is_file():
            continue
        if any(part in _EXCLUDED for part in path.parts):
            continue
        found.append(path)
    return found


def _line_count(path: Path) -> int:
    return sum(1 for _ in path.open(encoding="utf-8", errors="replace"))


def _first_doc(path: Path) -> str:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return ""
    doc = ast.get_docstring(tree) or ""
    return doc.strip().splitlines()[0] if doc.strip() else ""


def _cell(value: Any) -> str:
    text = str(value or "").replace("|", "\\|")
    return " ".join(text.split())


def _read_version() -> str:
    import tomllib

    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _package_rows(source_files: list[Path]) -> list[tuple[str, int, int, str]]:
    groups: dict[str, list[Path]] = {}
    for path in source_files:
        parts = path.relative_to(SRC).parts
        key = parts[0] if len(parts) > 1 else "(root)"
        groups.setdefault(key, []).append(path)

    rows: list[tuple[str, int, int, str]] = []
    for key in sorted(groups):
        files = groups[key]
        lines = sum(_line_count(path) for path in files)
        if key == "(root)":
            doc = "包根：版本、路径、配置、任务端口等"
        else:
            init = SRC / key / "__init__.py"
            doc = _first_doc(init) if init.is_file() else ""
        rows.append((key, len(files), lines, doc))
    return rows


def _test_rows(test_files: list[Path]) -> list[tuple[str, int, int]]:
    rows = []
    for path in test_files:
        text = path.read_text(encoding="utf-8", errors="replace")
        rows.append((_relative(path), _line_count(path), len(_TEST_METHOD.findall(text))))
    return rows


def _tool_rows() -> list[dict[str, Any]]:
    if not TOOLS_YAML.is_file():
        return []
    data = yaml.safe_load(TOOLS_YAML.read_text(encoding="utf-8")) or {}
    rows = []
    for item in data.get("tools") or []:
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _api_paths() -> list[str]:
    paths: set[str] = set()
    for path in _iter_files(SRC / "api", "*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        paths.update(_API_PATH.findall(text))
    return sorted(paths)


def _env_names() -> list[str]:
    names: set[str] = set()
    for path in (SRC / "settings.py", ROOT / "code" / ".env.example"):
        if path.is_file():
            names.update(_ENV_NAME.findall(path.read_text(encoding="utf-8", errors="replace")))
    if "OPENAI_API_KEY" in (ROOT / "code" / ".env.example").read_text(encoding="utf-8", errors="replace"):
        names.add("OPENAI_API_KEY")
    return sorted(names)


def _tree_hash(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(_relative(path).encode("utf-8"))
        digest.update(b"\0")
        digest.update(_sha256(path).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _build_markdown(version: str, data: dict[str, Any]) -> str:
    lines: list[str] = [
        f"# v{version} 版本清单",
        "",
        "> 由 `scripts/dev/version_manifest.py` 生成，不要手工修改。",
        f"> 生成时间：{data['generated_at']}",
        f"> Python：{data['python']}",
        "",
        "## 1. 汇总",
        "",
        "| 指标 | 数量 |",
        "| --- | ---: |",
        f"| Python 源文件 | {data['counts']['source_files']} |",
        f"| Python 源代码行 | {data['counts']['source_lines']} |",
        f"| Python 测试文件 | {data['counts']['test_files']} |",
        f"| 测试方法 | {data['counts']['test_methods']} |",
        f"| Markdown 文档（不含 versions/） | {data['counts']['markdown_files']} |",
        f"| 工具目录条目 | {data['counts']['tools']} |",
        f"| API 路径 | {data['counts']['api_paths']} |",
        f"| 环境变量名 | {data['counts']['env_names']} |",
        "",
        "## 2. 包与职责",
        "",
        "| 包 | 文件数 | 行数 | 职责 |",
        "| --- | ---: | ---: | --- |",
    ]
    for key, files, line_count, doc in data["package_rows"]:
        lines.append(f"| `{key}` | {files} | {line_count} | {_cell(doc)} |")

    lines.extend(
        [
            "",
            "## 3. 源文件",
            "",
            "| 文件 | 行数 | 模块说明 |",
            "| --- | ---: | --- |",
        ]
    )
    for path, lines_count, doc in data["source_rows"]:
        lines.append(f"| `{path}` | {lines_count} | {_cell(doc)} |")

    lines.extend(
        [
            "",
            "## 4. 测试文件",
            "",
            "| 文件 | 行数 | 测试方法 |",
            "| --- | ---: | ---: |",
        ]
    )
    for path, lines_count, methods in data["test_rows"]:
        lines.append(f"| `{path}` | {lines_count} | {methods} |")

    lines.extend(
        [
            "",
            "## 5. 工具目录",
            "",
            "| tool_id | 副作用 | ReAct | 风险 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for item in data["tools"]:
        tool_id = item.get("tool_id", "")
        side_effect = item.get("side_effect", "")
        react = "是" if item.get("allowed_in_react") else "否"
        risk = item.get("risk_level", "")
        lines.append(f"| `{tool_id}` | {side_effect} | {react} | {risk} |")

    lines.extend(["", "## 6. API 路径", ""])
    for path in data["api_paths"]:
        lines.append(f"- `{path}`")

    lines.extend(["", "## 7. 环境变量", ""])
    for name in data["env_names"]:
        lines.append(f"- `{name}`")

    lines.extend(
        [
            "",
            "## 8. 校验和",
            "",
            "| 对象 | SHA-256 |",
            "| --- | --- |",
            f"| `code/backend/pyproject.toml` | `{data['hashes']['pyproject']}` |",
            f"| `code/backend/requirements.lock` | `{data['hashes']['requirements']}` |",
            f"| 源码与测试树 | `{data['hashes']['tree']}` |",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    version = _read_version()
    source_files = _iter_files(SRC, "*.py")
    test_files = _iter_files(TESTS, "test_*.py")
    all_markdown = [
        path
        for path in _iter_files(ROOT, "*.md")
        if "versions" not in path.parts and ".git" not in path.parts
    ]
    tool_rows = _tool_rows()
    api_paths = _api_paths()
    env_names = _env_names()
    test_methods = sum(
        len(_TEST_METHOD.findall(path.read_text(encoding="utf-8", errors="replace")))
        for path in test_files
    )
    source_rows = [
        (_relative(path), _line_count(path), _first_doc(path)) for path in source_files
    ]

    tree_paths = _iter_files(SRC)
    tree_paths.extend(_iter_files(TESTS, "*.py"))
    tree_paths.extend([PYPROJECT, REQUIREMENTS])

    data: dict[str, Any] = {
        "version": version,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "counts": {
            "source_files": len(source_files),
            "source_lines": sum(_line_count(path) for path in source_files),
            "test_files": len(test_files),
            "test_methods": test_methods,
            "markdown_files": len(all_markdown),
            "tools": len(tool_rows),
            "api_paths": len(api_paths),
            "env_names": len(env_names),
        },
        "package_rows": _package_rows(source_files),
        "source_rows": source_rows,
        "test_rows": _test_rows(test_files),
        "tools": [
            {
                "tool_id": item.get("tool_id", ""),
                "side_effect": item.get("side_effect", ""),
                "allowed_in_react": bool(item.get("allowed_in_react")),
                "risk_level": item.get("risk_level", ""),
            }
            for item in tool_rows
        ],
        "api_paths": api_paths,
        "env_names": env_names,
        "hashes": {
            "pyproject": _sha256(PYPROJECT),
            "requirements": _sha256(REQUIREMENTS),
            "tree": _tree_hash(tree_paths),
        },
    }

    target = VERSIONS / f"v{version}"
    target.mkdir(parents=True, exist_ok=True)
    markdown = _build_markdown(version, data)
    (target / "INVENTORY.md").write_text(markdown, encoding="utf-8")
    manifest = {
        "version": version,
        "generated_at": data["generated_at"],
        "python": data["python"],
        "counts": data["counts"],
        "hashes": data["hashes"],
    }
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"已生成：{target / 'INVENTORY.md'}")
    print(f"已生成：{target / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
