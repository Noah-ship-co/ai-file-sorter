"""策略配置模块，负责读取和修改 config/policies.json 里的运行规则。"""

import copy
import json
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_POLICY_PATH = PROJECT_ROOT / "config" / "policies.json"

DEFAULT_POLICY = {
    "version": 1,
    "allowed_roots": [str(PROJECT_ROOT)],
    "knowledge_base": {
        "enabled": True,
        "index_dir": str(PROJECT_ROOT / "data"),
        "embedding_model": "BAAI/bge-small-zh-v1.5",
        "rerank_enabled": True,
        "rerank_model": "BAAI/bge-reranker-base",
        "rerank_top_n": 40,
        "semantic_weight": 0.70,
        "keyword_weight": 0.15,
        "rerank_weight": 0.15,
        "group_by_document": True,
        "candidate_multiplier": 8,
        "auto_use_persistent_index": True,
    },
    "security": {
        "allow_move": False,
        "require_review_for_risk": ["high", "critical"],
        "default_output_root": str(PROJECT_ROOT / "classification_results"),
        "default_classified_root": str(PROJECT_ROOT / "classified_output"),
        "vault_root": str(PROJECT_ROOT / "vault"),
    },
    "classification": {
        "min_confidence": 0.70,
        "ocr_engine": "auto",
        "incremental": True,
        "sensitive_context_review": True,
        "sensitive_review_model": "qwen2.5:1.5b",
    },
    "video_analysis": {
        "mode": "keyframes",
        "frame_count": 4,
        "frame_interval_seconds": 30,
        "audio_max_seconds": 600,
        "whisper_model": "base",
        "whisper_language": "",
    },
    "watch": {
        "roots": [],
        "interval_seconds": 10,
        "settle_seconds": 8,
        "action": "plan",
    },
    "server": {
        "host": "127.0.0.1",
        "port": 8765,
        "access_token": "",
    },
    "automation": {
        "scheduler_interval_seconds": 60,
        "default_index_interval_minutes": 1440,
        "default_retry_interval_minutes": 120,
    },
}


def load_policy(path: str | Path | None = None) -> dict[str, Any]:
    policy_path = Path(path) if path else DEFAULT_POLICY_PATH
    if not policy_path.exists():
        save_policy(DEFAULT_POLICY, policy_path)
        return copy.deepcopy(DEFAULT_POLICY)

    with policy_path.open("r", encoding="utf-8") as f:
        loaded = json.load(f)
    return merge_policy(copy.deepcopy(DEFAULT_POLICY), loaded)


def save_policy(policy: dict[str, Any], path: str | Path | None = None) -> Path:
    policy_path = Path(path) if path else DEFAULT_POLICY_PATH
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    with policy_path.open("w", encoding="utf-8") as f:
        json.dump(policy, f, ensure_ascii=False, indent=2)
    return policy_path


def merge_policy(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = merge_policy(base[key], value)
        else:
            base[key] = value
    return base


def get_allowed_roots(policy: dict[str, Any] | None = None) -> list[Path]:
    policy = policy or load_policy()
    roots = policy.get("allowed_roots") or []
    return [expand_policy_path(root).resolve(strict=False) for root in roots]


def expand_policy_path(value: str | Path) -> Path:
    text = str(value).replace("{PROJECT_ROOT}", str(PROJECT_ROOT))
    return Path(text).expanduser()


def set_policy_value(key_path: str, raw_value: str, path: str | Path | None = None) -> dict[str, Any]:
    policy = load_policy(path)
    value = parse_policy_value(raw_value)
    keys = [part for part in key_path.split(".") if part]
    if not keys:
        raise ValueError("策略键不能为空")

    cursor = policy
    for key in keys[:-1]:
        child = cursor.get(key)
        if not isinstance(child, dict):
            child = {}
            cursor[key] = child
        cursor = child
    cursor[keys[-1]] = value
    save_policy(policy, path)
    return policy


def add_allowed_root(root: str, path: str | Path | None = None) -> dict[str, Any]:
    policy = load_policy(path)
    resolved = str(expand_policy_path(root).resolve(strict=False))
    roots = [str(expand_policy_path(item).resolve(strict=False)) for item in policy.get("allowed_roots", [])]
    if resolved not in roots:
        roots.append(resolved)
    policy["allowed_roots"] = roots
    save_policy(policy, path)
    return policy


def parse_policy_value(raw_value: str) -> Any:
    try:
        return json.loads(raw_value)
    except json.JSONDecodeError:
        lowered = raw_value.lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
        return raw_value
