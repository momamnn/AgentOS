"""文稿检索。读取、切片和权限过滤在这里完成，业务查询词由调用方传入。"""

from purchase_os.rag.corpus import load_material_chunks, sample_equipment_chunks
from purchase_os.rag.retrieve import retrieve_allowed_chunks

__all__ = [
    "load_material_chunks",
    "retrieve_allowed_chunks",
    "sample_equipment_chunks",
]
