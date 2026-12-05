"""版本号管理工具。

版本规则（与 versions/README.md 一致）：

- ``x``：未发布保持 0；明确发布时执行 ``bump major``，x 加 1，y 归零。
- ``y``：功能增加时执行 ``bump minor``，y 加 1。
- ``z``：等于 git 总提交数；每次提交前执行一个 bump 命令，z 加 1。
  ``bump minor`` 和 ``bump major`` 也同时让 z 加 1，不重置 z。

``pyproject.toml`` 与 ``purchase_os.__version__`` 是两个必须同步的位置；
``check`` 会校验它们一致。

用法::

    python scripts/dev/version.py show
    python scripts/dev/version.py check
    python scripts/dev/version.py bump patch
    python scripts/dev/version.py bump minor
    python scripts/dev/version.py bump major
    python scripts/dev/version.py set 0.1.2
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "code" / "backend" / "pyproject.toml"
PACKAGE_INIT = ROOT / "code" / "backend" / "src" / "purchase_os" / "__init__.py"

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def read_pyproject_version() -> str:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def read_package_version() -> str:
    text = PACKAGE_INIT.read_text(encoding="utf-8")
    match = re.search(r'(?m)^__version__\s*=\s*"([^"]+)"', text)
    if match is None:
        raise SystemExit(f"找不到 __version__：{PACKAGE_INIT}")
    return match.group(1)


def parse_version(value: str) -> tuple[int, int, int]:
    match = _VERSION_RE.fullmatch(value.strip())
    if match is None:
        raise SystemExit(f"版本号必须是 x.y.z 形式：{value!r}")
    return tuple(int(part) for part in match.groups())


def format_version(parts: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in parts)


def bump_version(value: str, part: str) -> str:
    x, y, z = parse_version(value)
    if part == "patch":
        z += 1
    elif part == "minor":
        y += 1
        z += 1
    elif part == "major":
        x += 1
        y = 0
        z += 1
    else:
        raise SystemExit(f"未知版本段：{part}")
    return format_version((x, y, z))


def write_version(value: str) -> None:
    parse_version(value)

    pyproject_text = PYPROJECT.read_text(encoding="utf-8")
    pyproject_text, count = re.subn(
        r'(?m)^version\s*=\s*"[^"]+"',
        f'version = "{value}"',
        pyproject_text,
        count=1,
    )
    if count != 1:
        raise SystemExit(f"无法在 {PYPROJECT} 中定位 version")

    init_text = PACKAGE_INIT.read_text(encoding="utf-8")
    init_text, count = re.subn(
        r'(?m)^__version__\s*=\s*"[^"]+"',
        f'__version__ = "{value}"',
        init_text,
        count=1,
    )
    if count != 1:
        raise SystemExit(f"无法在 {PACKAGE_INIT} 中定位 __version__")

    PYPROJECT.write_text(pyproject_text, encoding="utf-8")
    PACKAGE_INIT.write_text(init_text, encoding="utf-8")


def check_version(use_git: bool = True) -> int:
    pyproject = read_pyproject_version()
    package = read_package_version()
    parse_version(pyproject)
    parse_version(package)
    if pyproject != package:
        print(f"版本不一致：pyproject={pyproject} package={package}")
        return 1
    if not use_git:
        print(f"版本一致：{pyproject}")
        return 0
    commits = git_commit_count()
    z = parse_version(pyproject)[2]
    if commits is None:
        print(f"版本一致：{pyproject}（git 尚无提交）")
    elif z < commits:
        print(f"版本落后：z={z}，git 总提交数={commits}")
        return 1
    elif z == commits:
        print(f"版本一致：{pyproject}（git 总提交数={commits}）")
    elif z == commits + 1:
        print(f"版本一致：{pyproject}（git 总提交数={commits}，z 已为下一次提交 +1）")
    else:
        print(f"版本超前：z={z}，git 总提交数={commits}；每次提交只能 +1")
        return 1
    return 0


def git_commit_count() -> int | None:
    """返回当前 HEAD 的总提交数；尚无提交或不是仓库时返回 None。"""
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "rev-list", "--count", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    text = result.stdout.strip()
    return int(text) if text.isdigit() else None


def show_version() -> int:
    current = read_pyproject_version()
    commits = git_commit_count()
    print(f"当前版本：{current}")
    print(f"git 提交数：{commits if commits is not None else '尚无提交'}")
    print(f"下一个 patch：{bump_version(current, 'patch')}")
    print(f"下一个 minor：{bump_version(current, 'minor')}")
    print(f"下一个 major：{bump_version(current, 'major')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="管理 purchase-os 的 x.y.z 版本号")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("show", help="显示当前版本和下一个版本")
    check = sub.add_parser("check", help="校验 pyproject 与包内 __version__ 一致")
    check.add_argument(
        "--no-git",
        action="store_true",
        help="只校验两个版本号，不比较 git 总提交数（CI 用）",
    )

    bump = sub.add_parser("bump", help="按规则递增版本号")
    bump.add_argument("part", choices=("patch", "minor", "major"))

    setter = sub.add_parser("set", help="显式设置版本号")
    setter.add_argument("version")

    args = parser.parse_args(argv)

    if args.command == "show":
        return show_version()
    if args.command == "check":
        return check_version(use_git=not args.no_git)
    if args.command == "bump":
        current = read_pyproject_version()
        target = bump_version(current, args.part)
        write_version(target)
        print(f"版本已更新：{current} -> {target}")
        return 0
    if args.command == "set":
        current = read_pyproject_version()
        write_version(args.version)
        print(f"版本已更新：{current} -> {args.version}")
        return 0
    parser.error("未知命令")
    return 2


if __name__ == "__main__":
    sys.exit(main())
