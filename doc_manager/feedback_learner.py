"""反馈学习模块，把用户改过的分类结果记下来，下次遇到相似文件时参考它。"""

from pathlib import Path
from collections import Counter


def apply_feedback(conn, recommendation: dict, profile: dict, path: Path) -> dict:
    feedback = find_feedback(conn, profile.get("content_hash", ""), str(path.resolve()))
    if not feedback:
        feedback = infer_preference(conn, path)
    if not feedback:
        return recommendation

    updated = dict(recommendation)
    new_category = feedback.get("new_category") or updated.get("category")
    new_subcategory = feedback.get("new_subcategory") or updated.get("subcategory")
    if new_category:
        updated["category"] = new_category
    if new_subcategory:
        updated["subcategory"] = new_subcategory
    updated["suggested_path"] = f"/{updated.get('category', '其他')}/{updated.get('subcategory', '待确认')}/"
    updated["confidence"] = max(float(updated.get("confidence") or 0.0), 0.88)
    updated["method"] = f"{updated.get('method', 'local_llm')}+feedback"
    reason = updated.get("reason", "")
    feedback_reason = feedback.get("reason") or "命中用户反馈"
    updated["reason"] = f"{reason}；命中用户偏好：{feedback_reason}".strip("；")
    updated["feedback_explanation"] = feedback_reason
    return updated


def find_feedback(conn, content_hash: str, file_path: str) -> dict | None:
    cursor = conn.cursor()
    if content_hash:
        cursor.execute("""
        SELECT new_category, new_subcategory, new_target_path, reason
        FROM user_feedback
        WHERE content_hash = ? AND (new_category != '' OR new_subcategory != '')
        ORDER BY id DESC
        LIMIT 1
        """, (content_hash,))
        row = cursor.fetchone()
        if row:
            return row_to_feedback(row)

    cursor.execute("""
    SELECT new_category, new_subcategory, new_target_path, reason
    FROM user_feedback
    WHERE file_path = ? AND (new_category != '' OR new_subcategory != '')
    ORDER BY id DESC
    LIMIT 1
    """, (file_path,))
    row = cursor.fetchone()
    if row:
        return row_to_feedback(row)

    name = Path(file_path).name.lower()
    cursor.execute("""
    SELECT file_path, new_category, new_subcategory, new_target_path, reason
    FROM user_feedback
    WHERE new_category != '' OR new_subcategory != ''
    ORDER BY id DESC
    LIMIT 200
    """)
    for old_path, category, subcategory, target_path, reason in cursor.fetchall():
        old_name = Path(old_path).name.lower()
        if old_name and old_name in name:
            return {
                "new_category": category,
                "new_subcategory": subcategory,
                "new_target_path": target_path,
                "reason": reason,
            }
        if token_overlap_score(old_name, name) >= 0.50:
            return {
                "new_category": category,
                "new_subcategory": subcategory,
                "new_target_path": target_path,
                "reason": f"{reason or '历史反馈'}；文件名 token 相似",
            }
    return None


def row_to_feedback(row) -> dict:
    return {
        "new_category": row[0] or "",
        "new_subcategory": row[1] or "",
        "new_target_path": row[2] or "",
        "reason": row[3] or "",
    }


def token_overlap_score(old_name: str, new_name: str) -> float:
    old_tokens = filename_tokens(old_name)
    new_tokens = filename_tokens(new_name)
    if not old_tokens or not new_tokens:
        return 0.0
    return len(old_tokens & new_tokens) / max(len(old_tokens), 1)


def filename_tokens(name: str) -> set[str]:
    import re

    stem = Path(name).stem.lower()
    tokens = {token for token in re.split(r"[\W_]+", stem) if len(token) >= 2}
    for ext in [Path(name).suffix.lower().lstrip(".")]:
        if ext:
            tokens.add(ext)
    return tokens


def feedback_preferences(conn, limit: int = 20) -> dict:
    cursor = conn.cursor()
    cursor.execute("""
    SELECT file_path, new_category, new_subcategory, feedback_type, reason
    FROM user_feedback
    WHERE new_category != '' OR new_subcategory != ''
    ORDER BY id DESC
    LIMIT 500
    """)
    category_counter = Counter()
    ext_counter = Counter()
    examples = []
    for file_path, category, subcategory, feedback_type, reason in cursor.fetchall():
        key = f"{category or '未分类'} / {subcategory or '待确认'}"
        category_counter[key] += 1
        suffix = Path(file_path).suffix.lower() or "无扩展名"
        ext_counter[f"{suffix} -> {key}"] += 1
        if len(examples) < limit:
            examples.append({
                "file_path": file_path,
                "category": category,
                "subcategory": subcategory,
                "feedback_type": feedback_type,
                "reason": reason,
            })
    return {
        "top_categories": [{"label": key, "count": value} for key, value in category_counter.most_common(limit)],
        "top_ext_rules": [{"label": key, "count": value} for key, value in ext_counter.most_common(limit)],
        "examples": examples,
    }


def infer_preference(conn, path: Path) -> dict | None:
    cursor = conn.cursor()
    suffix = path.suffix.lower()
    tokens = filename_tokens(path.name)
    cursor.execute("""
    SELECT file_path, new_category, new_subcategory, reason
    FROM user_feedback
    WHERE new_category != '' OR new_subcategory != ''
    ORDER BY id DESC
    LIMIT 1000
    """)
    scores = Counter()
    reasons = {}
    for file_path, category, subcategory, reason in cursor.fetchall():
        old_path = Path(file_path)
        key = (category or "", subcategory or "")
        score = 0.0
        if suffix and old_path.suffix.lower() == suffix:
            score += 0.45
        if same_parent_context(old_path, path):
            score += 0.35
        score += token_overlap_score(old_path.name.lower(), path.name.lower()) * 0.65
        if score >= 0.55:
            scores[key] += score
            reasons[key] = reason or "历史偏好推断"
    if not scores:
        return None
    (category, subcategory), score = scores.most_common(1)[0]
    if score < 0.75:
        return None
    return {
        "new_category": category,
        "new_subcategory": subcategory,
        "new_target_path": "",
        "reason": f"根据长期反馈偏好推断；{reasons.get((category, subcategory), '')}",
    }


def same_parent_context(old_path: Path, new_path: Path) -> bool:
    old_parts = {part.lower() for part in old_path.parent.parts[-3:]}
    new_parts = {part.lower() for part in new_path.parent.parts[-3:]}
    return bool(old_parts & new_parts)
