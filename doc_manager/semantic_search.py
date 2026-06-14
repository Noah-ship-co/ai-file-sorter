"""知识库语义搜索模块：本地 embedding 召回、中文关键词混合打分、可选大模型/交叉编码器重排。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import faiss
import numpy as np
import jieba
from sentence_transformers import CrossEncoder, SentenceTransformer

from database import list_search_chunks
from policy_engine import load_policy


DEFAULT_MODEL_NAME = "BAAI/bge-small-zh-v1.5"
DEFAULT_RERANK_MODEL = "BAAI/bge-reranker-base"


@dataclass
class SearchChunk:
    chunk_id: int
    document_id: int
    chunk_index: int
    content: str
    file_name: str
    file_path: str
    category: str | None
    subcategory: str | None
    file_ext: str
    risk_level: str | None
    ocr_status: str | None
    ocr_confidence: float | None
    tags: str | None
    modified_time: float | None
    target_policy: str | None
    review_required: bool
    quality_score: float | None


def knowledge_settings() -> dict[str, Any]:
    policy = load_policy()
    settings = policy.get("knowledge_base") or {}
    return {
        "enabled": bool(settings.get("enabled", True)),
        "embedding_model": settings.get("embedding_model") or DEFAULT_MODEL_NAME,
        "rerank_enabled": bool(settings.get("rerank_enabled", True)),
        "rerank_model": settings.get("rerank_model") or DEFAULT_RERANK_MODEL,
        "rerank_top_n": int(settings.get("rerank_top_n", 40)),
        "semantic_weight": float(settings.get("semantic_weight", 0.70)),
        "keyword_weight": float(settings.get("keyword_weight", 0.15)),
        "rerank_weight": float(settings.get("rerank_weight", 0.15)),
        "group_by_document": bool(settings.get("group_by_document", True)),
        "candidate_multiplier": int(settings.get("candidate_multiplier", 8)),
        "index_dir": settings.get("index_dir") or "data",
    }


@lru_cache(maxsize=4)
def get_embedding_model(model_name: str) -> SentenceTransformer:
    return SentenceTransformer(model_name)


@lru_cache(maxsize=2)
def get_rerank_model(model_name: str) -> CrossEncoder:
    return CrossEncoder(model_name)


def load_chunks(conn) -> list[SearchChunk]:
    return [
        SearchChunk(
            chunk_id=row[0],
            document_id=row[1],
            chunk_index=row[2],
            content=row[3],
            file_name=row[4],
            file_path=row[5],
            category=row[6],
            subcategory=row[7],
            file_ext=row[8],
            risk_level=row[9],
            ocr_status=row[10],
            ocr_confidence=row[11],
            tags=row[12],
            modified_time=row[13],
            target_policy=row[14],
            review_required=bool(row[15]),
            quality_score=parse_quality_score(row[16]),
        )
        for row in list_search_chunks(conn)
    ]


def build_semantic_index(chunks: list[SearchChunk], model_name: str = DEFAULT_MODEL_NAME):
    if not chunks:
        return None, None
    model = get_embedding_model(model_name)
    embeddings = encode_texts(model, [chunk.content for chunk in chunks])
    index = faiss.IndexFlatIP(embeddings.shape[1])
    index.add(embeddings)
    return model, index


def semantic_search(
    conn,
    query: str,
    top_k: int = 10,
    model_name: str | None = None,
    filters: dict | None = None,
    rerank: bool | None = None,
    rerank_model: str | None = None,
    group_by_document: bool | None = None,
    candidate_multiplier: int | None = None,
) -> list[dict]:
    settings = knowledge_settings()
    model_name = model_name or settings["embedding_model"]
    rerank = settings["rerank_enabled"] if rerank is None else rerank
    rerank_model = rerank_model or settings["rerank_model"]
    group_by_document = settings["group_by_document"] if group_by_document is None else group_by_document
    candidate_multiplier = candidate_multiplier or settings["candidate_multiplier"]

    chunks = filter_chunks(load_chunks(conn), filters or {})
    if not chunks or not query.strip():
        return []

    model, index = build_semantic_index(chunks, model_name)
    query_embedding = encode_texts(model, [query])
    limit = min(max(top_k * candidate_multiplier, top_k), len(chunks))
    scores, indices = index.search(query_embedding, limit)
    rows = build_rows(query, chunks, scores[0], indices[0], filters or {})
    rows = apply_rerank(query, rows, rerank, rerank_model, settings)
    rows = finalize_scores(rows, settings)
    if group_by_document:
        rows = group_document_results(rows)
    return rows[:top_k]


def encode_texts(model: SentenceTransformer, texts: list[str]) -> np.ndarray:
    return model.encode(
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    ).astype("float32")


def build_rows(query: str, chunks: list[SearchChunk], scores, indices, filters: dict) -> list[dict]:
    terms = query_tokens(query)
    rows = []
    for score, index_id in zip(scores, indices):
        if index_id < 0:
            continue
        chunk = chunks[int(index_id)]
        lexical = lexical_score(chunk, terms)
        semantic = float(score)
        rows.append({
            "chunk_id": chunk.chunk_id,
            "document_id": chunk.document_id,
            "chunk_index": chunk.chunk_index,
            "file_name": chunk.file_name,
            "file_path": chunk.file_path,
            "category": chunk.category,
            "subcategory": chunk.subcategory,
            "file_ext": chunk.file_ext,
            "risk_level": chunk.risk_level,
            "target_policy": chunk.target_policy,
            "review_required": chunk.review_required,
            "ocr_status": chunk.ocr_status,
            "quality_score": chunk.quality_score,
            "modified_time": chunk.modified_time,
            "content": chunk.content,
            "semantic_score": round(semantic, 4),
            "keyword_score": round(lexical, 4),
            "rerank_score": None,
            "highlight": build_highlight(chunk.content, terms),
            "match_reason": build_match_reason(chunk, terms, semantic, lexical, None),
        })
    return rows


def apply_rerank(query: str, rows: list[dict], enabled: bool, model_name: str, settings: dict[str, Any]) -> list[dict]:
    if not enabled or not rows:
        return rows
    top_n = min(int(settings.get("rerank_top_n", 40)), len(rows))
    try:
        model = get_rerank_model(model_name)
        pairs = [(query, build_rerank_text(row)) for row in rows[:top_n]]
        scores = model.predict(pairs)
        normalized = normalize_scores([float(score) for score in scores])
        for row, score in zip(rows[:top_n], normalized):
            row["rerank_score"] = round(score, 4)
            row["match_reason"] = build_match_reason_from_row(row)
    except Exception as exc:
        for row in rows:
            row["rerank_error"] = str(exc)
    return rows


def finalize_scores(rows: list[dict], settings: dict[str, Any]) -> list[dict]:
    semantic_weight = float(settings.get("semantic_weight", 0.70))
    keyword_weight = float(settings.get("keyword_weight", 0.15))
    rerank_weight = float(settings.get("rerank_weight", 0.15))
    for row in rows:
        rerank_score = row.get("rerank_score")
        if rerank_score is None:
            total_weight = semantic_weight + keyword_weight
            hybrid = (row["semantic_score"] * semantic_weight + row["keyword_score"] * keyword_weight) / max(total_weight, 0.0001)
        else:
            hybrid = row["semantic_score"] * semantic_weight + row["keyword_score"] * keyword_weight + rerank_score * rerank_weight
        row["hybrid_score"] = round(float(hybrid), 4)
    return sorted(rows, key=lambda item: item["hybrid_score"], reverse=True)


def group_document_results(rows: list[dict]) -> list[dict]:
    grouped: dict[int, dict] = {}
    counts: dict[int, int] = {}
    for row in rows:
        doc_id = int(row["document_id"])
        counts[doc_id] = counts.get(doc_id, 0) + 1
        if doc_id not in grouped or row["hybrid_score"] > grouped[doc_id]["hybrid_score"]:
            grouped[doc_id] = dict(row)
    result = []
    for doc_id, row in grouped.items():
        row["matched_chunks_count"] = counts[doc_id]
        result.append(row)
    return sorted(result, key=lambda item: item["hybrid_score"], reverse=True)


def filter_chunks(chunks: list[SearchChunk], filters: dict) -> list[SearchChunk]:
    result = []
    for chunk in chunks:
        if filters.get("risk") and str(chunk.risk_level or "none") != filters["risk"]:
            continue
        if filters.get("policy") and str(chunk.target_policy or "") != filters["policy"]:
            continue
        if filters.get("category") and filters["category"] not in str(chunk.category or ""):
            continue
        if filters.get("ext") and str(chunk.file_ext or "").lower() != normalize_ext(filters["ext"]):
            continue
        if filters.get("ocr_status") and str(chunk.ocr_status or "") != filters["ocr_status"]:
            continue
        if filters.get("review") is not None and chunk.review_required != filters["review"]:
            continue
        if filters.get("quality") == "low" and (chunk.quality_score is None or chunk.quality_score > 0.45):
            continue
        if filters.get("source") and filters["source"].lower() not in chunk.file_path.lower():
            continue
        result.append(chunk)
    return result


def parse_quality_score(value: str | None) -> float | None:
    if not value:
        return None
    try:
        import json
        data = json.loads(value)
        score = data.get("quality_score")
        return float(score) if score is not None else None
    except (ValueError, TypeError):
        return None


def normalize_ext(value: str) -> str:
    value = str(value or "").lower().strip()
    return value if value.startswith(".") else f".{value}"


def query_tokens(query: str) -> list[str]:
    """Use jieba for Chinese segmentation, while keeping alphanumeric and short n-gram fallback terms."""
    query = query or ""
    tokens: list[str] = []

    tokens.extend(token.lower() for token in re.split(r"[\W_]+", query) if token.strip())
    tokens.extend(jieba.cut_for_search(query))

    chinese_text = "".join(re.findall(r"[\u4e00-\u9fff]+", query))
    for size in (2, 3):
        tokens.extend(chinese_text[i:i + size] for i in range(max(0, len(chinese_text) - size + 1)))

    return dedupe_tokens(tokens)


def dedupe_tokens(tokens: list[str]) -> list[str]:
    deduped = []
    seen = set()
    for token in tokens:
        normalized = normalize_token(token)
        if normalized and normalized not in seen:
            deduped.append(normalized)
            seen.add(normalized)
    return deduped


def normalize_token(token: str) -> str:
    return str(token or "").strip().lower()


def lexical_score(chunk: SearchChunk, terms: list[str]) -> float:
    return lexical_score_dict({
        "content": chunk.content,
        "file_name": chunk.file_name,
        "tags": chunk.tags,
        "category": f"{chunk.category or ''} {chunk.subcategory or ''}",
    }, terms)


def lexical_score_dict(item: dict, terms: list[str]) -> float:
    if not terms:
        return 0.0
    haystacks = {
        "content": str(item.get("content") or "").lower(),
        "file_name": str(item.get("file_name") or "").lower(),
        "tags": str(item.get("tags") or "").lower(),
        "category": str(item.get("category") or "").lower(),
    }
    score = 0.0
    for term in terms:
        term = term.lower()
        if term in haystacks["file_name"]:
            score += 0.35
        if term in haystacks["tags"]:
            score += 0.25
        if term in haystacks["category"]:
            score += 0.2
        if term in haystacks["content"]:
            score += 0.2
    return min(1.0, score / max(len(terms), 1))


def build_highlight(content: str, terms: list[str], width: int = 260) -> str:
    content = content or ""
    lowered = content.lower()
    matched = ""
    index = -1
    for term in terms:
        index = lowered.find(term.lower())
        if index >= 0:
            matched = term
            break
    if index < 0:
        return content[:width].replace("\n", " ")
    start = max(0, index - width // 3)
    snippet = content[start:start + width].replace("\n", " ")
    return snippet.replace(matched, f"[{matched}]") if matched else snippet


def build_rerank_text(row: dict) -> str:
    return "\n".join([
        f"文件名：{row.get('file_name') or ''}",
        f"分类：{row.get('category') or ''}/{row.get('subcategory') or ''}",
        f"标签/策略：{row.get('target_policy') or ''}",
        f"内容：{row.get('content') or ''}",
    ])[:4096]


def normalize_scores(scores: list[float]) -> list[float]:
    if not scores:
        return []
    if len(scores) == 1:
        return [1.0]
    min_score = min(scores)
    max_score = max(scores)
    if math.isclose(min_score, max_score):
        return [0.5 for _ in scores]
    return [(score - min_score) / (max_score - min_score) for score in scores]


def build_match_reason(chunk: SearchChunk, terms: list[str], semantic: float, lexical: float, rerank: float | None) -> str:
    row = {"file_name": chunk.file_name, "tags": chunk.tags, "content": chunk.content, "semantic_score": semantic, "keyword_score": lexical, "rerank_score": rerank}
    return build_match_reason_from_row(row, terms)


def build_match_reason_from_row(row: dict, terms: list[str] | None = None) -> str:
    reasons = [f"语义相似度 {float(row.get('semantic_score') or 0):.4f}"]
    if row.get("rerank_score") is not None:
        reasons.append(f"重排分 {float(row.get('rerank_score') or 0):.4f}")
    if float(row.get("keyword_score") or 0) > 0:
        terms = terms or query_tokens(str(row.get("content") or ""))
        matched = []
        lower_name = str(row.get("file_name") or "").lower()
        lower_tags = str(row.get("tags") or "").lower()
        lower_content = str(row.get("content") or "").lower()
        for term in terms:
            term = normalize_token(term)
            if term in lower_name:
                matched.append(f"文件名命中“{term}”")
            elif term in lower_tags:
                matched.append(f"标签命中“{term}”")
            elif term in lower_content:
                matched.append(f"正文命中“{term}”")
        if matched:
            reasons.append("；".join(matched[:3]))
    return "；".join(reasons)
