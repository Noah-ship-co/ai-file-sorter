"""SQLite 数据库模块，项目里的文件、画像、决策、缓存和反馈都会落到这里。"""

import json
import sqlite3
from pathlib import Path
allowed_tables = [
    "documents",
    "chunks",
    "file_profiles",
    "classification_decisions",
    "file_cache",
    "processing_runs",
    "failed_tasks",
    "index_metadata",
]

def connect_db(db_path: str = "data/docs.db"):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(db_path)


def init_db(conn):
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_path TEXT UNIQUE NOT NULL,
        file_name TEXT NOT NULL,
        file_ext TEXT NOT NULL,
        file_size INTEGER NOT NULL,
        modified_time REAL NOT NULL,
        content_hash TEXT NOT NULL,
        text_length INTEGER NOT NULL,
        preview TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL,
        chunk_index INTEGER NOT NULL,
        content TEXT NOT NULL,
        FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
    )
    """)

    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_chunks_document_id
    ON chunks(document_id)
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS file_profiles (
        document_id INTEGER PRIMARY KEY,
        content_hash TEXT NOT NULL,
        native_text_length INTEGER NOT NULL,
        ocr_text_length INTEGER NOT NULL,
        ocr_engine TEXT,
        ocr_status TEXT,
        ocr_confidence REAL,
        ocr_error TEXT,
        image_quality_json TEXT,
        image_fingerprint_json TEXT,
        sensitive_json TEXT,
        profile_json TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS classification_decisions (
        document_id INTEGER PRIMARY KEY,
        decision_id TEXT,
        decision_action TEXT,
        target_policy TEXT,
        review_required INTEGER,
        relation_type TEXT,
        relation_group_id TEXT,
        duplicate_policy TEXT,
        evidence_json TEXT,
        conflicts_json TEXT,
        decision_json TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS user_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_path TEXT NOT NULL,
        content_hash TEXT,
        old_category TEXT,
        old_subcategory TEXT,
        new_category TEXT,
        new_subcategory TEXT,
        new_target_path TEXT,
        feedback_type TEXT NOT NULL,
        reason TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS category_aliases (
        alias TEXT PRIMARY KEY,
        canonical_category TEXT NOT NULL,
        canonical_subcategory TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS file_cache (
        cache_key TEXT PRIMARY KEY,
        file_path TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        file_size INTEGER NOT NULL,
        modified_time REAL NOT NULL,
        ocr_engine TEXT,
        llm_model TEXT,
        vision_model TEXT,
        no_llm INTEGER,
        pipeline_version TEXT,
        text TEXT,
        chunks_json TEXT,
        recommendation_json TEXT,
        profile_json TEXT,
        status TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS processing_runs (
        run_id TEXT PRIMARY KEY,
        command TEXT NOT NULL,
        root_path TEXT,
        output_dir TEXT,
        classified_output TEXT,
        config_json TEXT,
        status TEXT NOT NULL,
        started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        finished_at TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS failed_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT,
        file_path TEXT NOT NULL,
        stage TEXT NOT NULL,
        error TEXT NOT NULL,
        retry_count INTEGER DEFAULT 0,
        status TEXT DEFAULT 'failed',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS index_metadata (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    ensure_column(cursor, "documents", "category", "TEXT")
    ensure_column(cursor, "documents", "subcategory", "TEXT")
    ensure_column(cursor, "documents", "content_type", "TEXT")
    ensure_column(cursor, "documents", "classify_method", "TEXT")
    ensure_column(cursor, "documents", "classify_confidence", "REAL")
    ensure_column(cursor, "documents", "classify_reason", "TEXT")
    ensure_column(cursor, "documents", "tags", "TEXT")
    ensure_column(cursor, "documents", "suggested_path", "TEXT")
    ensure_column(cursor, "documents", "recommend_confidence", "REAL")
    ensure_column(cursor, "documents", "recommend_reason", "TEXT")
    ensure_column(cursor, "documents", "recommend_method", "TEXT")
    ensure_column(cursor, "documents", "risk_level", "TEXT")
    ensure_column(cursor, "documents", "ocr_status", "TEXT")
    ensure_column(cursor, "documents", "ocr_confidence", "REAL")

    conn.commit()


def ensure_column(cursor, table_name: str, column_name: str, column_type: str):
    if table_name not in allowed_tables:
        raise ValueError("Invalid table name")
    cursor.execute(f"PRAGMA table_info({table_name})")
    columns = {row[1] for row in cursor.fetchall()}
    if column_name not in columns:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")


def save_document(conn, info: dict, chunks: list[str]):
    cursor = conn.cursor()

    cursor.execute("SELECT id FROM documents WHERE file_path = ?", (info["file_path"],))
    row = cursor.fetchone()

    if row:
        document_id = row[0]
        cursor.execute("""
        UPDATE documents
        SET file_name = ?,
            file_ext = ?,
            file_size = ?,
            modified_time = ?,
            content_hash = ?,
            text_length = ?,
            preview = ?,
            content_type = ?,
            category = ?,
            subcategory = ?,
            classify_method = ?,
            classify_confidence = ?,
            classify_reason = ?,
            tags = ?,
            suggested_path = ?,
            recommend_confidence = ?,
            recommend_reason = ?,
            recommend_method = ?,
            risk_level = ?,
            ocr_status = ?,
            ocr_confidence = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """, (
            info["file_name"],
            info["file_ext"],
            info["file_size"],
            info["modified_time"],
            info["content_hash"],
            info["text_length"],
            info["preview"],
            info.get("content_type"),
            info.get("category"),
            info.get("subcategory"),
            info.get("classify_method"),
            info.get("classify_confidence"),
            info.get("classify_reason"),
            info.get("tags"),
            info.get("suggested_path"),
            info.get("recommend_confidence"),
            info.get("recommend_reason"),
            info.get("recommend_method"),
            info.get("risk_level"),
            info.get("ocr_status"),
            info.get("ocr_confidence"),
            document_id
        ))
    else:
        cursor.execute("""
        INSERT INTO documents (
            file_path, file_name, file_ext, file_size,
            modified_time, content_hash, text_length, preview,
            content_type, category, subcategory, classify_method, classify_confidence, classify_reason,
            tags, suggested_path, recommend_confidence, recommend_reason,
            recommend_method, risk_level, ocr_status, ocr_confidence
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            info["file_path"],
            info["file_name"],
            info["file_ext"],
            info["file_size"],
            info["modified_time"],
            info["content_hash"],
            info["text_length"],
            info["preview"],
            info.get("content_type"),
            info.get("category"),
            info.get("subcategory"),
            info.get("classify_method"),
            info.get("classify_confidence"),
            info.get("classify_reason"),
            info.get("tags"),
            info.get("suggested_path"),
            info.get("recommend_confidence"),
            info.get("recommend_reason"),
            info.get("recommend_method"),
            info.get("risk_level"),
            info.get("ocr_status"),
            info.get("ocr_confidence")
        ))
        document_id = cursor.lastrowid

    cursor.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))

    for i, chunk in enumerate(chunks):
        cursor.execute("""
        INSERT INTO chunks (document_id, chunk_index, content)
        VALUES (?, ?, ?)
        """, (document_id, i, chunk))

    conn.commit()
    return document_id


def save_file_profile(conn, document_id: int, profile: dict):
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO file_profiles (
        document_id, content_hash, native_text_length, ocr_text_length,
        ocr_engine, ocr_status, ocr_confidence, ocr_error,
        image_quality_json, image_fingerprint_json, sensitive_json, profile_json,
        updated_at
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
    ON CONFLICT(document_id) DO UPDATE SET
        content_hash = excluded.content_hash,
        native_text_length = excluded.native_text_length,
        ocr_text_length = excluded.ocr_text_length,
        ocr_engine = excluded.ocr_engine,
        ocr_status = excluded.ocr_status,
        ocr_confidence = excluded.ocr_confidence,
        ocr_error = excluded.ocr_error,
        image_quality_json = excluded.image_quality_json,
        image_fingerprint_json = excluded.image_fingerprint_json,
        sensitive_json = excluded.sensitive_json,
        profile_json = excluded.profile_json,
        updated_at = CURRENT_TIMESTAMP
    """, (
        document_id,
        profile.get("content_hash", ""),
        len(profile.get("native_text") or ""),
        len(profile.get("ocr_text") or ""),
        profile.get("ocr_engine", ""),
        profile.get("ocr_status", ""),
        profile.get("ocr_confidence", 0.0),
        profile.get("ocr_error", ""),
        json.dumps(profile.get("image_quality") or {}, ensure_ascii=False),
        json.dumps(profile.get("image_fingerprint") or {}, ensure_ascii=False),
        json.dumps(profile.get("sensitive") or {}, ensure_ascii=False),
        json.dumps(profile, ensure_ascii=False, default=str),
    ))
    conn.commit()


def save_classification_decision(conn, document_id: int, decision: dict):
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO classification_decisions (
        document_id, decision_id, decision_action, target_policy,
        review_required, relation_type, relation_group_id, duplicate_policy,
        evidence_json, conflicts_json, decision_json, updated_at
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
    ON CONFLICT(document_id) DO UPDATE SET
        decision_id = excluded.decision_id,
        decision_action = excluded.decision_action,
        target_policy = excluded.target_policy,
        review_required = excluded.review_required,
        relation_type = excluded.relation_type,
        relation_group_id = excluded.relation_group_id,
        duplicate_policy = excluded.duplicate_policy,
        evidence_json = excluded.evidence_json,
        conflicts_json = excluded.conflicts_json,
        decision_json = excluded.decision_json,
        updated_at = CURRENT_TIMESTAMP
    """, (
        document_id,
        decision.get("decision_id", ""),
        decision.get("decision_action", ""),
        decision.get("target_policy", ""),
        1 if decision.get("review_required") else 0,
        decision.get("relation_type", ""),
        decision.get("relation_group_id", ""),
        decision.get("duplicate_policy", ""),
        json.dumps(decision.get("evidence") or [], ensure_ascii=False),
        json.dumps(decision.get("conflicts") or [], ensure_ascii=False),
        json.dumps(decision, ensure_ascii=False, default=str),
    ))
    conn.commit()


def save_user_feedback(conn, feedback: dict):
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO user_feedback (
        file_path, content_hash, old_category, old_subcategory,
        new_category, new_subcategory, new_target_path,
        feedback_type, reason
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        feedback.get("file_path", ""),
        feedback.get("content_hash", ""),
        feedback.get("old_category", ""),
        feedback.get("old_subcategory", ""),
        feedback.get("new_category", ""),
        feedback.get("new_subcategory", ""),
        feedback.get("new_target_path", ""),
        feedback.get("feedback_type", "manual_edit"),
        feedback.get("reason", ""),
    ))
    conn.commit()


def save_category_alias(conn, alias: str, canonical_category: str, canonical_subcategory: str = ""):
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO category_aliases (alias, canonical_category, canonical_subcategory)
    VALUES (?, ?, ?)
    ON CONFLICT(alias) DO UPDATE SET
        canonical_category = excluded.canonical_category,
        canonical_subcategory = excluded.canonical_subcategory
    """, (alias, canonical_category, canonical_subcategory))
    conn.commit()


def get_file_cache(conn, cache_key: str):
    cursor = conn.cursor()
    cursor.execute("""
    SELECT text, chunks_json, recommendation_json, profile_json
    FROM file_cache
    WHERE cache_key = ? AND status = 'success'
    """, (cache_key,))
    return cursor.fetchone()


def save_file_cache(conn, cache_entry: dict):
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO file_cache (
        cache_key, file_path, content_hash, file_size, modified_time,
        ocr_engine, llm_model, vision_model, no_llm, pipeline_version,
        text, chunks_json, recommendation_json, profile_json, status,
        updated_at
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
    ON CONFLICT(cache_key) DO UPDATE SET
        file_path = excluded.file_path,
        content_hash = excluded.content_hash,
        file_size = excluded.file_size,
        modified_time = excluded.modified_time,
        ocr_engine = excluded.ocr_engine,
        llm_model = excluded.llm_model,
        vision_model = excluded.vision_model,
        no_llm = excluded.no_llm,
        pipeline_version = excluded.pipeline_version,
        text = excluded.text,
        chunks_json = excluded.chunks_json,
        recommendation_json = excluded.recommendation_json,
        profile_json = excluded.profile_json,
        status = excluded.status,
        updated_at = CURRENT_TIMESTAMP
    """, (
        cache_entry.get("cache_key", ""),
        cache_entry.get("file_path", ""),
        cache_entry.get("content_hash", ""),
        cache_entry.get("file_size", 0),
        cache_entry.get("modified_time", 0.0),
        cache_entry.get("ocr_engine", ""),
        cache_entry.get("llm_model", ""),
        cache_entry.get("vision_model", ""),
        1 if cache_entry.get("no_llm") else 0,
        cache_entry.get("pipeline_version", ""),
        cache_entry.get("text", ""),
        json.dumps(cache_entry.get("chunks") or [], ensure_ascii=False),
        json.dumps(cache_entry.get("recommendation") or {}, ensure_ascii=False),
        json.dumps(cache_entry.get("profile") or {}, ensure_ascii=False, default=str),
        cache_entry.get("status", "success"),
    ))
    conn.commit()


def cache_stats(conn) -> dict:
    cursor = conn.cursor()
    cursor.execute("SELECT status, COUNT(*) FROM file_cache GROUP BY status")
    by_status = {row[0]: row[1] for row in cursor.fetchall()}
    cursor.execute("SELECT COUNT(*) FROM file_cache")
    total = cursor.fetchone()[0]
    return {"total": total, "by_status": by_status}


def clear_file_cache(conn, stage: str | None = None):
    cursor = conn.cursor()
    if stage in {None, "all"}:
        cursor.execute("DELETE FROM file_cache")
    else:
        cursor.execute("DELETE FROM file_cache WHERE ocr_engine = ? OR pipeline_version = ?", (stage, stage))
    conn.commit()


def create_processing_run(conn, command: str, root_path: str, output_dir: str, classified_output: str = "", config: dict | None = None) -> str:
    from datetime import datetime

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO processing_runs (
        run_id, command, root_path, output_dir, classified_output,
        config_json, status
    )
    VALUES (?, ?, ?, ?, ?, ?, 'running')
    """, (
        run_id,
        command,
        root_path,
        output_dir,
        classified_output,
        json.dumps(config or {}, ensure_ascii=False),
    ))
    conn.commit()
    return run_id


def finish_processing_run(conn, run_id: str, status: str = "success"):
    cursor = conn.cursor()
    cursor.execute("""
    UPDATE processing_runs
    SET status = ?, finished_at = CURRENT_TIMESTAMP
    WHERE run_id = ?
    """, (status, run_id))
    conn.commit()


def record_failed_task(conn, run_id: str, file_path: str, stage: str, error: str):
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO failed_tasks (run_id, file_path, stage, error)
    VALUES (?, ?, ?, ?)
    """, (run_id, file_path, stage, error))
    conn.commit()


def list_processing_runs(conn, limit: int = 20):
    cursor = conn.cursor()
    cursor.execute("""
    SELECT run_id, command, root_path, output_dir, classified_output, status, started_at, finished_at
    FROM processing_runs
    ORDER BY started_at DESC
    LIMIT ?
    """, (limit,))
    return cursor.fetchall()


def list_failed_tasks(conn, run_id: str | None = None):
    cursor = conn.cursor()
    if run_id:
        cursor.execute("""
        SELECT id, run_id, file_path, stage, error, retry_count, status, created_at
        FROM failed_tasks
        WHERE run_id = ? AND status = 'failed'
        ORDER BY id ASC
        """, (run_id,))
    else:
        cursor.execute("""
        SELECT id, run_id, file_path, stage, error, retry_count, status, created_at
        FROM failed_tasks
        WHERE status = 'failed'
        ORDER BY id ASC
        """)
    return cursor.fetchall()


def mark_failed_task_retried(conn, task_id: int, status: str):
    cursor = conn.cursor()
    cursor.execute("""
    UPDATE failed_tasks
    SET retry_count = retry_count + 1,
        status = ?,
        updated_at = CURRENT_TIMESTAMP
    WHERE id = ?
    """, (status, task_id))
    conn.commit()


def list_category_aliases(conn):
    cursor = conn.cursor()
    cursor.execute("""
    SELECT alias, canonical_category, canonical_subcategory, created_at
    FROM category_aliases
    ORDER BY canonical_category, alias
    """)
    return cursor.fetchall()


def list_document_records(conn):
    cursor = conn.cursor()
    cursor.execute("""
    SELECT
        documents.id,
        documents.file_name,
        documents.file_path,
        documents.file_ext,
        documents.content_hash,
        documents.category,
        documents.subcategory,
        documents.content_type,
        documents.recommend_confidence,
        documents.risk_level,
        documents.ocr_status,
        documents.ocr_confidence,
        classification_decisions.target_policy,
        classification_decisions.review_required,
        classification_decisions.relation_type,
        classification_decisions.relation_group_id,
        classification_decisions.duplicate_policy,
        classification_decisions.evidence_json,
        classification_decisions.conflicts_json,
        file_profiles.image_quality_json,
        file_profiles.sensitive_json
    FROM documents
    LEFT JOIN classification_decisions ON classification_decisions.document_id = documents.id
    LEFT JOIN file_profiles ON file_profiles.document_id = documents.id
    ORDER BY documents.updated_at DESC, documents.id DESC
    """)
    return cursor.fetchall()


def list_documents(conn, limit: int = 20):
    cursor = conn.cursor()
    cursor.execute("""
    SELECT id, file_name, file_ext, file_size, text_length, category,
           subcategory, content_type, tags, suggested_path, recommend_confidence, preview
    FROM documents
    ORDER BY updated_at DESC, id DESC
    LIMIT ?
    """, (limit,))
    return cursor.fetchall()


def list_search_chunks(conn):
    cursor = conn.cursor()
    cursor.execute("""
    SELECT
        chunks.id,
        chunks.document_id,
        chunks.chunk_index,
        chunks.content,
        documents.file_name,
        documents.file_path,
        documents.category,
        documents.subcategory,
        documents.file_ext,
        documents.risk_level,
        documents.ocr_status,
        documents.ocr_confidence,
        documents.tags,
        documents.modified_time,
        classification_decisions.target_policy,
        classification_decisions.review_required,
        file_profiles.image_quality_json
    FROM chunks
    JOIN documents ON documents.id = chunks.document_id
    LEFT JOIN classification_decisions ON classification_decisions.document_id = documents.id
    LEFT JOIN file_profiles ON file_profiles.document_id = documents.id
    ORDER BY documents.id ASC, chunks.chunk_index ASC
    """)
    return cursor.fetchall()
