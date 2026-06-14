"""分类缓存模块，主要是为了避免同一个文件反复跑 OCR 和本地模型。"""

import hashlib
import json
import os
from pathlib import Path

from database import get_file_cache, save_file_cache


PIPELINE_VERSION = "stage7.1-video-cache-signature"


def build_cache_identity(
    path: Path,
    ocr_engine: str,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    video_analysis: str = "keyframes",
) -> dict:
    stat = path.stat()
    content_hash = sha256_file(path)
    payload = {
        "content_hash": content_hash,
        "file_size": stat.st_size,
        "modified_time": stat.st_mtime,
        "ocr_engine": ocr_engine,
        "llm_model": llm_model,
        "vision_model": vision_model,
        "no_llm": bool(no_llm),
        "video_analysis": video_analysis,
        "video_signature": build_video_signature(video_analysis),
        "pipeline_version": PIPELINE_VERSION,
    }
    cache_key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        **payload,
        "cache_key": cache_key,
        "file_path": str(path.resolve()),
    }


def load_cached_classification(conn, identity: dict):
    row = get_file_cache(conn, identity["cache_key"])
    if not row:
        return None
    text, chunks_json, recommendation_json, profile_json = row
    try:
        chunks = json.loads(chunks_json or "[]")
        recommendation = json.loads(recommendation_json or "{}")
        profile = json.loads(profile_json or "{}")
    except json.JSONDecodeError:
        return None
    profile["file_path"] = identity["file_path"]
    profile["content_hash"] = identity["content_hash"]
    return text or "", chunks, recommendation, profile


def save_cached_classification(
    conn,
    identity: dict,
    text: str,
    chunks: list[str],
    recommendation: dict,
    profile: dict,
):
    save_file_cache(conn, {
        **identity,
        "text": text,
        "chunks": chunks,
        "recommendation": recommendation,
        "profile": profile,
        "status": "success",
    })


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            data = f.read(1024 * 1024)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


def build_video_signature(video_analysis: str) -> dict:
    return {
        "mode": video_analysis,
        "frames": os.environ.get("AI_SORTER_VIDEO_FRAMES", ""),
        "frame_interval": os.environ.get("AI_SORTER_VIDEO_FRAME_INTERVAL", ""),
        "audio_max_seconds": os.environ.get("AI_SORTER_AUDIO_MAX_SECONDS", ""),
        "whisper_model": os.environ.get("AI_SORTER_WHISPER_MODEL", ""),
        "whisper_language": os.environ.get("AI_SORTER_WHISPER_LANGUAGE", ""),
        "whisper_device": os.environ.get("AI_SORTER_WHISPER_DEVICE", ""),
        "whisper_compute": os.environ.get("AI_SORTER_WHISPER_COMPUTE", ""),
    }
