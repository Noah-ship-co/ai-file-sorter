"""偏好导入导出模块，用来把用户的分类习惯迁移到新的数据库或机器上。"""

import json
from datetime import datetime
from pathlib import Path

from database import save_user_feedback
from feedback_learner import feedback_preferences


FEEDBACK_FIELDS = [
    "file_path",
    "content_hash",
    "old_category",
    "old_subcategory",
    "new_category",
    "new_subcategory",
    "new_target_path",
    "feedback_type",
    "reason",
    "created_at",
]


def export_preferences(conn, output_path: str) -> dict:
    cursor = conn.cursor()
    cursor.execute(f"""
    SELECT {", ".join(FEEDBACK_FIELDS)}
    FROM user_feedback
    ORDER BY id ASC
    """)
    rows = [dict(zip(FEEDBACK_FIELDS, row)) for row in cursor.fetchall()]
    data = {
        "schema": "ai-file-sorter-preferences-v1",
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "feedback_count": len(rows),
        "summary": feedback_preferences(conn),
        "feedback": rows,
    }
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"path": str(path.resolve()), "feedback_count": len(rows)}


def import_preferences(conn, input_path: str) -> dict:
    path = Path(input_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "ai-file-sorter-preferences-v1":
        raise ValueError("偏好文件 schema 不匹配")
    rows = data.get("feedback") or []
    existing = existing_feedback_keys(conn)
    imported = 0
    skipped = 0
    for row in rows:
        feedback = {key: row.get(key, "") for key in FEEDBACK_FIELDS}
        key = feedback_key(feedback)
        if key in existing:
            skipped += 1
            continue
        save_user_feedback(conn, feedback)
        existing.add(key)
        imported += 1
    return {"path": str(path.resolve()), "imported": imported, "skipped": skipped}


def existing_feedback_keys(conn) -> set[tuple]:
    cursor = conn.cursor()
    cursor.execute("""
    SELECT file_path, content_hash, new_category, new_subcategory, new_target_path, feedback_type, reason
    FROM user_feedback
    """)
    return {tuple(row) for row in cursor.fetchall()}


def feedback_key(feedback: dict) -> tuple:
    return (
        feedback.get("file_path", ""),
        feedback.get("content_hash", ""),
        feedback.get("new_category", ""),
        feedback.get("new_subcategory", ""),
        feedback.get("new_target_path", ""),
        feedback.get("feedback_type", ""),
        feedback.get("reason", ""),
    )
