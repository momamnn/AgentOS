"""读取原始文稿并切片。没有文稿时退回内置手册和 BOM。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from purchase_os.paths import knowledge_dir


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


# 文稿随包发布在 purchase_os/resources/knowledge，可用环境变量覆盖。
_MATERIALS_DIR = knowledge_dir() / "materials"
_FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n(.*)\Z", re.DOTALL)
_HEADING = re.compile(r"(?m)^(#{1,3})\s+(.+?)\s*$")
_DRAWING_NO = re.compile(r"图号[:：]\s*([A-Za-z0-9-]+)")
_BOM_NODE = re.compile(r"BOM节点[:：]\s*([A-Za-z0-9_-]+)")
_MATERIAL_CHUNK_SIZE = 320
_MATERIAL_CHUNK_OVERLAP = 40
_MATERIAL_SEPARATORS = ["\n\n", "\n", "。", ".", " "]


@dataclass(slots=True)
class _Document:
    page_content: str
    metadata: dict[str, Any] = field(default_factory=dict)


class _Splitter:
    """按窗口切开正文。未提供分隔符时仍按固定长度切，内置短文保持原样。"""

    def __init__(
        self,
        *,
        chunk_size: int = 160,
        chunk_overlap: int = 20,
        separators: list[str] | None = None,
    ) -> None:
        self.chunk_size = chunk_size
        self.chunk_overlap = min(chunk_overlap, max(chunk_size - 1, 0))
        self.separators = separators or []

    def split(self, text: str, metadata: dict[str, Any]) -> list[_Document]:
        chunks: list[_Document] = []
        start = 0
        while start < len(text):
            end = min(start + self.chunk_size, len(text))
            if self.separators and end < len(text):
                end = self._best_cut(text, start, end)
            piece = text[start:end].strip()
            if piece:
                chunks.append(_Document(piece, dict(metadata)))
            if end >= len(text):
                break
            start = max(end - self.chunk_overlap, start + 1)
        return chunks

    def _best_cut(self, text: str, start: int, end: int) -> int:
        window = text[start:end]
        best = -1
        for separator in self.separators:
            pos = window.rfind(separator)
            if pos > best:
                best = pos + len(separator)
        if best > max(20, self.chunk_overlap):
            return start + best
        return end


def _builtin_equipment_chunks() -> list[dict[str, Any]]:
    """没有原始文稿时使用的 HY-CNC-900 维护手册和 BOM。"""
    manual = {
        "doc_id": "manual-eq1001",
        "version": "v2026.04",
        "doc_type": "maintenance_manual",
        "permission_tags": ["service"],
        "source_uri": "manual://HY-CNC-900/v2026.04",
        "text": (
            "Alarm E42 with intermittent shutdown usually indicates spindle "
            "temperature drift. Check coolant pressure, spindle fan, and recent "
            "maintenance history before replacing the controller."
        ),
    }
    bom = {
        "doc_id": "bom-eq1001",
        "version": "v17",
        "doc_type": "bom",
        "permission_tags": ["service", "spares"],
        "source_uri": "bom://HY-CNC-900/v17",
        "text": (
            "For HY-CNC-900 spindle cooling faults, preferred spare parts are "
            "SP-FAN-09 and SP-COOL-17. High-value controller replacement requires "
            "service manager confirmation."
        ),
    }
    splitter = _Splitter()
    chunks: list[dict[str, Any]] = []
    for document in (manual, bom):
        metadata = {key: value for key, value in document.items() if key != "text"}
        for piece in splitter.split(document["text"], metadata):
            chunks.append(
                {
                    "chunk_id": _new_id("chunk"),
                    "text": piece.page_content,
                    **piece.metadata,
                }
            )
    return chunks


def _parse_front_matter(block: str) -> dict[str, str]:
    """解析文稿开头的键值。只按第一个冒号拆分，避免 URI 被截断。"""
    meta: dict[str, str] = {}
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip()
    return meta


def _sections_of(body: str) -> list[tuple[str | None, str]]:
    """按 Markdown 标题切开。标题留在切片正文里，关键词才能命中章节名。"""
    matches = list(_HEADING.finditer(body))
    if not matches:
        return [(None, body)]
    sections: list[tuple[str | None, str]] = []
    if matches[0].start() > 0:
        preamble = body[: matches[0].start()].strip()
        if preamble:
            sections.append((None, preamble))
    for index, match in enumerate(matches):
        title = match.group(2).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        section_body = body[start:end].strip()
        section_text = f"{title}\n{section_body}".strip() if section_body else title
        if section_text:
            sections.append((title, section_text))
    return sections


def load_material_chunks(materials_dir: Path | None = None) -> list[dict[str, Any]]:
    """读取原始文稿并切片。目录缺失或没有合格文稿时返回空列表。"""
    root = materials_dir or _MATERIALS_DIR
    if not root.is_dir():
        return []
    splitter = _Splitter(
        chunk_size=_MATERIAL_CHUNK_SIZE,
        chunk_overlap=_MATERIAL_CHUNK_OVERLAP,
        separators=_MATERIAL_SEPARATORS,
    )
    chunks: list[dict[str, Any]] = []
    paths = sorted(
        path
        for path in root.iterdir()
        if path.is_file() and path.suffix.lower() in {".md", ".txt"}
    )
    for path in paths:
        text = path.read_text(encoding="utf-8-sig")
        matched = _FRONT_MATTER.match(text)
        if matched is None:
            continue
        meta = _parse_front_matter(matched.group(1))
        body = matched.group(2).strip()
        tags = [
            item.strip()
            for item in meta.get("permission_tags", "").split(",")
            if item.strip()
        ]
        required = ("doc_id", "version", "doc_type", "product_model", "source_uri")
        if not body or not tags or any(not meta.get(key) for key in required):
            continue
        page = 1
        for title, section_text in _sections_of(body):
            drawing = _DRAWING_NO.search(section_text)
            bom_node = _BOM_NODE.search(section_text)
            metadata = {
                "doc_id": meta["doc_id"],
                "version": meta["version"],
                "doc_type": meta["doc_type"],
                "product_model": meta["product_model"],
                "permission_tags": tags,
                "source_uri": meta["source_uri"],
                "section": title,
                "drawing_no": drawing.group(1) if drawing else meta.get("drawing_no") or None,
                "bom_node": bom_node.group(1) if bom_node else meta.get("bom_node") or None,
            }
            for piece in splitter.split(section_text, metadata):
                chunks.append(
                    {
                        "chunk_id": _new_id("chunk"),
                        "text": piece.page_content,
                        "page": page,
                        **piece.metadata,
                    }
                )
                page += 1
    return chunks


def sample_equipment_chunks(materials_dir: Path | None = None) -> list[dict[str, Any]]:
    """优先读取 resources/knowledge/materials；没有文稿时仍返回内置手册和 BOM。"""
    loaded = load_material_chunks(materials_dir)
    if loaded:
        return loaded
    return _builtin_equipment_chunks()
