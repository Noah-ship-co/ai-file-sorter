"""文件关系检测模块，负责发现重复文件、近似图片和版本序列。"""

import re
from collections import defaultdict


VERSION_RE = re.compile(r"(?:^|[_\-\s(（])(?:v(?:ersion)?\s*\d+(?:\.\d+)*|final|最终|定稿|修订|修改版)(?:$|[_\-\s)）])", re.I)


def detect_relations(items: list[dict]) -> dict[str, dict]:
    relations = {item["path"]: default_relation() for item in items}
    mark_exact_duplicates(items, relations)
    mark_near_image_duplicates(items, relations)
    mark_versions(items, relations)
    return relations


def default_relation() -> dict:
    return {
        "relation_type": "unique",
        "relation_group_id": "",
        "duplicate_policy": "keep",
        "relation_reason": "",
    }


def mark_exact_duplicates(items: list[dict], relations: dict[str, dict]) -> None:
    groups = defaultdict(list)
    for item in items:
        content_hash = item.get("profile", {}).get("content_hash") or item.get("info", {}).get("content_hash")
        if content_hash:
            groups[content_hash].append(item)

    for content_hash, group in groups.items():
        if len(group) < 2:
            continue
        group_id = f"sha256:{content_hash[:12]}"
        keeper = choose_keeper(group)
        for item in group:
            path = item["path"]
            relations[path] = {
                "relation_type": "exact_duplicate",
                "relation_group_id": group_id,
                "duplicate_policy": "keep" if item is keeper else "duplicate",
                "relation_reason": "SHA-256 完全相同",
            }


def mark_near_image_duplicates(items: list[dict], relations: dict[str, dict]) -> None:
    groups = defaultdict(list)
    for item in items:
        fingerprint = item.get("profile", {}).get("image_fingerprint") or {}
        key = fingerprint.get("dhash") or fingerprint.get("ahash")
        if key and fingerprint.get("status") == "ok":
            groups[key].append(item)

    for key, group in groups.items():
        if len(group) < 2:
            continue
        group_id = f"image:{key[:12]}"
        keeper = choose_keeper(group)
        for item in group:
            path = item["path"]
            current = relations[path]
            if current["relation_type"] == "exact_duplicate":
                continue
            relations[path] = {
                "relation_type": "near_duplicate_image",
                "relation_group_id": group_id,
                "duplicate_policy": "keep" if item is keeper else "duplicate",
                "relation_reason": "图片感知指纹相同或高度相似",
            }


def mark_versions(items: list[dict], relations: dict[str, dict]) -> None:
    buckets = defaultdict(list)
    for item in items:
        stem = item["path"].stem
        if not VERSION_RE.search(stem):
            continue
        normalized = VERSION_RE.sub(" ", stem)
        normalized = re.sub(r"\s+", " ", normalized).strip().lower()
        if normalized:
            buckets[normalized].append(item)

    for key, group in buckets.items():
        if len(group) < 2:
            continue
        group_id = f"version:{abs(hash(key)) & 0xffffffff:x}"
        for item in group:
            path = item["path"]
            current = relations[path]
            if current["relation_type"] != "unique":
                continue
            relations[path] = {
                "relation_type": "version_sequence",
                "relation_group_id": group_id,
                "duplicate_policy": "keep",
                "relation_reason": "文件名显示为同一资料的版本序列",
            }


def choose_keeper(group: list[dict]) -> dict:
    return sorted(group, key=keeper_score, reverse=True)[0]


def keeper_score(item: dict) -> tuple:
    profile = item.get("profile") or {}
    quality = profile.get("image_quality") or {}
    score = quality.get("quality_score")
    try:
        quality_score = float(score) if score is not None else 0.5
    except (TypeError, ValueError):
        quality_score = 0.5
    text_length = len(profile.get("combined_text") or "")
    file_size = item["path"].stat().st_size if item["path"].exists() else 0
    return quality_score, text_length, file_size
