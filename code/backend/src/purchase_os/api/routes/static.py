"""静态页面与资源定位。"""

from __future__ import annotations

from pathlib import Path

from purchase_os.settings import settings

_ASSET_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
}


def frontend_dir() -> Path:
    """显式配置优先，其次源码树 frontend，最后 cwd/frontend。"""
    configured = settings().server.frontend_dir
    if configured is not None:
        return configured
    default = Path(__file__).resolve().parents[5] / "frontend"
    return default if default.is_dir() else Path.cwd() / "frontend"


def frontend_asset(url_path: str) -> tuple[Path, str] | None:
    """定位界面页或 static 下的文件。拒绝跳出前端目录。"""
    if url_path in {"/", "/index.html"}:
        page = frontend_dir() / "index.html"
        if not page.is_file():
            return None
        return page, "text/html; charset=utf-8"
    prefix = "/static/"
    if not url_path.startswith(prefix):
        return None
    relative = url_path[len(prefix) :]
    if not relative or "\\" in relative or relative.startswith("/"):
        return None
    parts = Path(relative).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return None
    root = (frontend_dir() / "static").resolve()
    target = (root / relative).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if not target.is_file():
        return None
    media = _ASSET_TYPES.get(target.suffix.lower())
    if media is None:
        return None
    return target, media
