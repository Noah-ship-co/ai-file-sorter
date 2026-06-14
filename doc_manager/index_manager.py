"""持久化知识库索引模块：FAISS 向量索引、JSONL 元数据、状态校验、重排搜索。"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_MODEL_NAME = "BAAI/bge-small-zh-v1.5"
DEFAULT_RERANK_MODEL = "BAAI/bge-reranker-base"

INDEX_NAME = "faiss.index"
META_NAME = "faiss_meta.jsonl"
STATUS_NAME = "faiss_status.json"
SCHEMA_VERSION = 2


def index_paths(index_dir: str = "data") -> tuple[Path, Path, Path]:
    root = Path(index_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root / INDEX_NAME, root / META_NAME, root / STATUS_NAME


def build_persistent_index(conn, model_name: str = DEFAULT_MODEL_NAME, index_dir: str = "data") -> dict:
    import faiss
    from semantic_search import encode_texts, load_chunks, get_embedding_model, knowledge_settings

    settings = knowledge_settings()
    model_name = model_name or settings["embedding_model"]
    chunks = load_chunks(conn)
    index_path, meta_path, status_path = index_paths(index_dir)
    if not chunks:
        status = build_status("empty", 0, model_name, 0, conn)
        write_status_atomic(status_path, status)
        remove_if_exists(index_path)
        remove_if_exists(meta_path)
        return status

    model = get_embedding_model(model_name)
    embeddings = encode_texts(model, [chunk.content for chunk in chunks])

    index = faiss.IndexFlatIP(embeddings.shape[1])
    index.add(embeddings)

    metadata = [chunk.__dict__ for chunk in chunks]
    status = build_status("ok", len(chunks), model_name, int(embeddings.shape[1]), conn)

    write_faiss_atomic(index, index_path)
    write_jsonl_atomic(meta_path, metadata)
    write_status_atomic(status_path, status)
    return status


def search_persistent_index(
    query: str,
    top_k: int = 10,
    model_name: str | None = None,
    filters: dict | None = None,
    index_dir: str = "data",
    rerank: bool | None = None,
    rerank_model: str | None = None,
    group_by_document: bool | None = None,
    candidate_multiplier: int | None = None,
) -> list[dict]:
    import faiss
    from semantic_search import (
        apply_rerank,
        build_highlight,
        build_match_reason_from_row,
        encode_texts,
        finalize_scores,
        get_embedding_model,
        group_document_results,
        knowledge_settings,
        lexical_score_dict,
        query_tokens,
    )

    settings = knowledge_settings()
    model_name = model_name or settings["embedding_model"]
    rerank = settings["rerank_enabled"] if rerank is None else rerank
    rerank_model = rerank_model or settings["rerank_model"]
    group_by_document = settings["group_by_document"] if group_by_document is None else group_by_document
    candidate_multiplier = candidate_multiplier or settings["candidate_multiplier"]

    index_path, meta_path, status_path = index_paths(index_dir)
    if not index_path.exists() or not meta_path.exists():
        return []

    metadata = load_metadata(meta_path)
    if not metadata:
        return []
    status = read_status(status_path)
    if status.get("count") and int(status.get("count") or 0) != len(metadata):
        return []
    if status.get("model") and status.get("model") != model_name:
        return []

    model = get_embedding_model(model_name)
    query_embedding = encode_texts(model, [query])
    index = faiss.read_index(str(index_path))
    if index.ntotal != len(metadata):
        return []

    limit = min(max(top_k * candidate_multiplier, top_k), len(metadata))
    scores, indices = index.search(query_embedding, limit)
    terms = query_tokens(query)
    rows = []
    for score, index_id in zip(scores[0], indices[0]):
        if index_id < 0 or index_id >= len(metadata):
            continue
        item = dict(metadata[int(index_id)])
        if not metadata_matches(item, filters or {}):
            continue
        semantic = float(score)
        lexical = lexical_score_dict({
            "content": item.get("content"),
            "file_name": item.get("file_name"),
            "tags": item.get("tags"),
            "category": f"{item.get('category') or ''} {item.get('subcategory') or ''}",
        }, terms)
        item["semantic_score"] = round(semantic, 4)
        item["keyword_score"] = round(lexical, 4)
        item["rerank_score"] = None
        item["highlight"] = build_highlight(str(item.get("content") or ""), terms)
        item["match_reason"] = build_match_reason_from_row(item, terms)
        rows.append(item)

    rows = apply_rerank(query, rows, rerank, rerank_model, settings)
    rows = finalize_scores(rows, settings)
    if group_by_document:
        rows = group_document_results(rows)
    return rows[:top_k]


def index_status(index_dir: str = "data") -> dict:
    index_path, meta_path, status_path = index_paths(index_dir)
    data = read_status(status_path)
    metadata_count = count_jsonl(meta_path) if meta_path.exists() else 0
    data.update({
        "schema_version": data.get("schema_version", SCHEMA_VERSION),
        "index_exists": index_path.exists(),
        "metadata_exists": meta_path.exists(),
        "metadata_count": metadata_count,
        "index_path": str(index_path.resolve()),
        "metadata_path": str(meta_path.resolve()),
        "status_path": str(status_path.resolve()),
    })
    if data.get("count") is not None and metadata_count and int(data.get("count") or 0) != metadata_count:
        data["status"] = "stale"
        data["warning"] = "状态记录的向量数量与元数据行数不一致，请重建索引。"
    return data


def load_metadata(meta_path: Path) -> list[dict]:
    items = []
    with meta_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return items


def metadata_matches(item: dict, filters: dict) -> bool:
    if filters.get("risk") and str(item.get("risk_level") or "none") != filters["risk"]:
        return False
    if filters.get("policy") and str(item.get("target_policy") or "") != filters["policy"]:
        return False
    if filters.get("category") and filters["category"] not in str(item.get("category") or ""):
        return False
    if filters.get("ext") and str(item.get("file_ext") or "").lower() != normalize_ext(filters["ext"]):
        return False
    if filters.get("ocr_status") and str(item.get("ocr_status") or "") != filters["ocr_status"]:
        return False
    if filters.get("review") is not None and bool(item.get("review_required")) != filters["review"]:
        return False
    if filters.get("quality") == "low":
        score = item.get("quality_score")
        if score is None or float(score) > 0.45:
            return False
    if filters.get("source") and filters["source"].lower() not in str(item.get("file_path") or "").lower():
        return False
    return True


def normalize_ext(value: str) -> str:
    value = str(value or "").lower().strip()
    return value if value.startswith(".") else f".{value}"


def build_status(status: str, count: int, model_name: str, embedding_dim: int, conn) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "count": count,
        "model": model_name,
        "embedding_dim": embedding_dim,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "db_path": database_path(conn),
        "db_mtime": database_mtime(conn),
    }


def database_path(conn) -> str:
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
        return str(Path(row[2]).resolve(strict=False)) if row and row[2] else ""
    except Exception:
        return ""


def database_mtime(conn) -> float | None:
    path = database_path(conn)
    if not path:
        return None
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def write_faiss_atomic(index, path: Path) -> None:
    import faiss
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".index", dir=str(path.parent)) as tmp:
        tmp_path = Path(tmp.name)
    try:
        faiss.write_index(index, str(tmp_path))
        os.replace(tmp_path, path)
    finally:
        remove_if_exists(tmp_path)


def write_jsonl_atomic(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8", dir=str(path.parent), suffix=".jsonl") as tmp:
        tmp_path = Path(tmp.name)
        for row in rows:
            tmp.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    os.replace(tmp_path, path)


def write_status_atomic(path: Path, status: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8", dir=str(path.parent), suffix=".json") as tmp:
        tmp_path = Path(tmp.name)
        json.dump(status, tmp, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def read_status(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"status": "invalid"}


def count_jsonl(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def remove_if_exists(path: Path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
