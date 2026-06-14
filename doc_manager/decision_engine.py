"""整理决策引擎，把模型分类、风险、质量、重复关系等信号合成最终策略。"""

import hashlib

import json
from collections import Counter, defaultdict

from category_registry import normalize_category, normalize_tags


LOW_QUALITY_THRESHOLD = 0.45
LOW_OCR_CONFIDENCE = 0.45


def make_decision(recommendation: dict, profile: dict, relation: dict | None = None) -> dict:
    relation = relation or {}
    decision = dict(recommendation)
    category, subcategory = normalize_category(
        decision.get("category", ""),
        decision.get("subcategory", ""),
    )
    decision["category"] = category
    decision["subcategory"] = subcategory
    decision["tags"] = normalize_tags(decision.get("tags", []))
    decision["suggested_path"] = f"/{category}/{subcategory}/"

    evidence = []
    conflicts = []
    target_policy = "normal"
    review_required = False

    risk_level = str(decision.get("risk_level") or (profile.get("sensitive") or {}).get("risk_level") or "none").lower()
    quality = profile.get("image_quality") or {}
    quality_score = safe_float(quality.get("quality_score"), None)
    ocr_status = profile.get("ocr_status", "")
    ocr_confidence = safe_float(profile.get("ocr_confidence"), 0.0)
    file_ext = str(profile.get("file_ext") or "").lower()
    is_image = bool(quality.get("is_image")) or file_ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
    relation_type = relation.get("relation_type", "unique")
    duplicate_policy = relation.get("duplicate_policy", "keep")

    if profile.get("combined_text"):
        evidence.append("使用原生文本/OCR 文本作为分类依据")
    if decision.get("reason"):
        evidence.append(decision["reason"])
    if risk_level == "critical" or (risk_level == "high" and should_isolate_sensitive(profile)):
        target_policy = "security"
        evidence.append((profile.get("sensitive") or {}).get("summary") or "发现高风险敏感信息")
    elif risk_level == "high":
        target_policy = "review"
        review_required = True
        evidence.append((profile.get("sensitive") or {}).get("summary") or "高风险线索需要人工复核")
    elif duplicate_policy == "duplicate":
        target_policy = "duplicate"
        review_required = False
        evidence.append(relation.get("relation_reason") or "检测到重复文件")
    elif relation_type == "version_sequence":
        target_policy = "version"
        evidence.append(relation.get("relation_reason") or "检测到版本文件")
    elif quality_score is not None and quality_score <= LOW_QUALITY_THRESHOLD:
        target_policy = "low_quality"
        review_required = True
        evidence.append("图片质量较低，建议复核或重新扫描")
    elif ocr_status == "failed" and not is_image:
        target_policy = "rescan"
        review_required = True
        conflicts.append(f"OCR 失败：{profile.get('ocr_error', '')}")
    elif ocr_status == "failed" and is_image:
        evidence.append("图片 OCR 未识别到文字，保留视觉分类结果")
    elif ocr_status == "ok" and ocr_confidence < LOW_OCR_CONFIDENCE:
        target_policy = "review"
        review_required = True
        conflicts.append("OCR 置信度较低")

    confidence = safe_float(decision.get("confidence"), 0.0)
    if target_policy in {"review", "low_quality", "rescan"}:
        confidence = min(confidence, 0.69)
    if target_policy == "security":
        confidence = max(confidence, 0.85)
    decision["confidence"] = round(max(0.0, min(1.0, confidence)), 2)

    if confidence < 0.70 and target_policy == "normal":
        target_policy = "review"
        review_required = True
        conflicts.append("分类置信度低于自动归档阈值")

    decision.update({
        "decision_id": build_decision_id(profile, decision, relation),
        "target_policy": target_policy,
        "review_required": review_required,
        "evidence": evidence[:8],
        "conflicts": conflicts[:8],
        "risk_level": risk_level,
        "relation_type": relation_type,
        "relation_group_id": relation.get("relation_group_id", ""),
        "duplicate_policy": duplicate_policy,
        "decision_action": "review" if review_required else "archive",
        "method": f"{decision.get('method', 'local_llm')}+decision",
    })
    decision["reason"] = build_reason(decision)
    return decision


def apply_consistency(decisions: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for decision in decisions:
        key = consistency_key(decision)
        if key:
            groups[key].append(decision)

    for group in groups.values():
        if len(group) < 3:
            continue
        categories = Counter(item.get("category", "") for item in group)
        subcategories = Counter(item.get("subcategory", "") for item in group)
        category = categories.most_common(1)[0][0]
        subcategory = subcategories.most_common(1)[0][0]
        for item in group:
            if item.get("target_policy") not in {"normal", "review"}:
                continue
            if item.get("category") != category or item.get("subcategory") != subcategory:
                item["evidence"].append(f"批量一致性校正为 {category}/{subcategory}")
                item["category"] = category
                item["subcategory"] = subcategory
                item["suggested_path"] = f"/{category}/{subcategory}/"
                item["reason"] = build_reason(item)
    return decisions


def consistency_key(decision: dict) -> str:
    category = decision.get("category", "")
    tags = decision.get("tags") or []
    if category in {"其他", "图片资料"} and not tags:
        return ""
    tag_key = " ".join(sorted(str(tag) for tag in tags[:3]))
    return f"{category}|{tag_key}"


def build_decision_id(profile: dict, decision: dict, relation: dict) -> str:
    payload = json.dumps({
        "hash": profile.get("content_hash", ""),
        "category": decision.get("category", ""),
        "subcategory": decision.get("subcategory", ""),
        "relation": relation.get("relation_group_id", ""),
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def should_isolate_sensitive(profile: dict) -> bool:
    sensitive = profile.get("sensitive") or {}
    matches = sensitive.get("matches") or []
    concrete_types = {"身份证号", "手机号", "银行卡号", "可能的密钥", "私钥", "护照号"}
    if any(item.get("type") in concrete_types and item.get("samples") for item in matches):
        return True
    review = sensitive.get("context_review") or {}
    action = str(review.get("recommended_action") or "")
    if any(word in action for word in ("隔离", "加密")):
        return True
    return False


def build_reason(decision: dict) -> str:
    parts = []
    if decision.get("target_policy") == "security":
        parts.append("敏感风险优先，进入安全隔离")
    elif decision.get("target_policy") == "review" and decision.get("risk_level") == "high":
        parts.append("高风险线索需要人工复核")
    elif decision.get("target_policy") == "duplicate":
        parts.append("重复文件，进入重复文件区")
    elif decision.get("target_policy") == "low_quality":
        parts.append("图片质量较低，进入低质量复核")
    elif decision.get("target_policy") == "rescan":
        parts.append("OCR 失败，建议重新扫描")
    elif decision.get("target_policy") == "version":
        parts.append("识别为版本序列文件")
    parts.extend(decision.get("evidence") or [])
    if decision.get("conflicts"):
        parts.append("冲突：" + "；".join(decision["conflicts"]))
    return "；".join(part for part in parts if part)[:500]


def safe_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
