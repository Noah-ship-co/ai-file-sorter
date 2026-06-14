"""本地工作台的 API 服务入口，我把前端需要的数据和操作都集中放在这里。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query
from fastapi import Header, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from database import (
    cache_stats,
    clear_file_cache,
    connect_db,
    init_db,
    list_failed_tasks,
    list_processing_runs,
    save_user_feedback,
)
from diagnostics import collect_diagnostics
from feedback_learner import feedback_preferences
from job_queue import enqueue_job, list_jobs, load_history, scheduler_status, update_job
from organizer import apply_sort_plan, load_sort_plan, undo_apply_report
from path_guard import ensure_allowed_path
from policy_engine import load_policy, save_policy, set_policy_value
from preference_portability import export_preferences, import_preferences
from review_manager import edit_plan_entry


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".webm"}
TEXT_PREVIEW_LIMIT = 12000
PROJECT_ROOT = Path(__file__).resolve().parents[1]
MAIN_SCRIPT = PROJECT_ROOT / "doc_manager" / "main.py"
OLLAMA_SCRIPT = PROJECT_ROOT / "scripts" / "start_ollama.ps1"
INSTALL_SCRIPT = PROJECT_ROOT / "scripts" / "install_local.ps1"
GENERATED_OUTPUT_FILES = {
    "classification_results.csv",
    "classification_results.jsonl",
    "sort_plan.csv",
    "sort_plan.jsonl",
    "apply_report.csv",
    "apply_report.jsonl",
    "undo_report.csv",
    "undo_report.jsonl",
}


UI_DIR = Path(__file__).resolve().parent / "ui"


class PolicyPatch(BaseModel):
    key: str
    value: str


class PlanEdit(BaseModel):
    plan_path: str
    source: str
    category: str | None = None
    subcategory: str | None = None
    target_path: str | None = None


class BatchApprove(BaseModel):
    plan_path: str
    sources: list[str] | None = None


class PlanDrop(BaseModel):
    plan_path: str
    source: str | None = None
    sources: list[str] | None = None
    category: str
    subcategory: str | None = None


class PlanApply(BaseModel):
    plan_path: str
    report_dir: str | None = None
    move: bool = False
    staging: bool = False


class UndoApply(BaseModel):
    apply_report_path: str
    report_dir: str | None = None


class QueueRequest(BaseModel):
    action: str
    interval_minutes: float | None = None
    run_at: str | None = None
    priority: int = 50
    max_attempts: int = 3
    retry_delay_seconds: float = 300


class QueueAction(BaseModel):
    action: str


class PreferenceTransfer(BaseModel):
    path: str | None = None


class WorkbenchAction(BaseModel):
    action: str
    input_dir: str | None = None
    output_dir: str | None = None
    classified_dir: str | None = None
    db_path: str | None = None
    plan_path: str | None = None
    ocr_engine: str = "auto"
    video_analysis: str = "keyframes"
    video_strength: str = "balanced"
    min_confidence: float = 0.70
    no_llm: bool = False
    incremental: bool = True
    staging: bool = True
    move: bool = False
    diagnostic_reports: bool = False
    extract_archives: bool = False
    index_dir: str | None = None
    password: str | None = None
    source: str | None = None
    output_path: str | None = None
    delete_original: bool = False
    overwrite: bool = False


def create_app(db_path: str = "data/docs.db") -> FastAPI:
    app = FastAPI(title="Local AI File Sorter", version="5.0")
    app.state.db_path = db_path

    if UI_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

    @app.middleware("http")
    async def token_guard(request: Request, call_next):
        policy = load_policy()
        token = (policy.get("server") or {}).get("access_token") or ""
        if token and request.url.path.startswith("/api"):
            provided = request.headers.get("x-ai-file-sorter-token")
            if provided != token:
                return JSONResponse({"detail": "访问令牌无效"}, status_code=401)
        return await call_next(request)

    @app.get("/")
    def index():
        index_path = UI_DIR / "index.html"
        if index_path.exists():
            return FileResponse(index_path)
        return JSONResponse({"status": "ui_missing"})

    @app.get("/api/health")
    def health():
        policy = load_policy()
        return {
            "status": "ok",
            "db_path": str(Path(app.state.db_path).resolve(strict=False)),
            "allowed_roots": policy.get("allowed_roots", []),
        }

    @app.get("/api/diagnostics")
    def diagnostics():
        return collect_diagnostics(app.state.db_path)

    @app.get("/api/policy")
    def get_policy():
        return load_policy()

    @app.get("/api/workbench/defaults")
    def workbench_defaults():
        return {
            "project_root": str(PROJECT_ROOT),
            "input_dir": str(PROJECT_ROOT),
            "output_dir": "classification_results",
            "classified_dir": "classified_output",
            "db_path": app.state.db_path,
            "plan_path": "classification_results/sort_plan.jsonl",
            "index_dir": "classification_results",
            "ocr_engine": "auto",
            "video_analysis": "keyframes",
            "video_strength": "balanced",
            "min_confidence": 0.70,
        }

    @app.post("/api/workbench/action")
    def run_workbench_action(payload: WorkbenchAction):
        try:
            command = build_workbench_command(payload, app.state.db_path)
            if command.get("direct") is not None:
                return {
                    "status": "ok",
                    "action": payload.action,
                    "returncode": 0,
                    "command": redact_command(command.get("display_args") or command["args"]),
                    "stdout": json.dumps(command["direct"], ensure_ascii=False, indent=2),
                    "stderr": "",
                    "result": command["direct"],
                }
            result = subprocess.run(
                command["args"],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=command.get("env") or subprocess_env(),
                timeout=command.get("timeout") or None,
            )
            return {
                "status": "ok" if result.returncode == 0 else "failed",
                "action": payload.action,
                "returncode": result.returncode,
                "command": redact_command(command["display_args"]),
                "stdout": result.stdout[-20000:],
                "stderr": result.stderr[-12000:],
            }
        except subprocess.TimeoutExpired as exc:
            return {
                "status": "running_or_timeout",
                "action": payload.action,
                "command": payload.action,
                "stdout": (exc.stdout or "")[-20000:] if isinstance(exc.stdout, str) else "",
                "stderr": (exc.stderr or "")[-12000:] if isinstance(exc.stderr, str) else "",
                "detail": "命令仍在运行或超过网页等待时间。长任务建议使用队列或桌面 GUI。",
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/policy")
    def patch_policy(patch: PolicyPatch):
        try:
            return set_policy_value(patch.key, patch.value)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/stats")
    def stats():
        conn = connect_db(app.state.db_path)
        init_db(conn)
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM documents")
            total = cursor.fetchone()[0]
            cursor.execute("SELECT risk_level, COUNT(*) FROM documents GROUP BY risk_level")
            risk = {row[0] or "none": row[1] for row in cursor.fetchall()}
            cursor.execute("SELECT category, COUNT(*) FROM documents GROUP BY category ORDER BY COUNT(*) DESC LIMIT 10")
            categories = [{"category": row[0] or "未分类", "count": row[1]} for row in cursor.fetchall()]
            cursor.execute("""
                SELECT COUNT(*)
                FROM classification_decisions
                WHERE review_required = 1
            """)
            review_required = cursor.fetchone()[0]
            return {
                "documents": total,
                "review_required": review_required,
                "risk": risk,
                "categories": categories,
                "cache": cache_stats(conn),
            }
        finally:
            conn.close()

    @app.get("/api/jobs")
    def jobs(limit: int = Query(20, ge=1, le=100)):
        conn = connect_db(app.state.db_path)
        init_db(conn)
        try:
            rows = list_processing_runs(conn, limit)
            return [
                {
                    "run_id": row[0],
                    "command": row[1],
                    "root_path": row[2],
                    "output_dir": row[3],
                    "classified_output": row[4],
                    "status": row[5],
                    "started_at": row[6],
                    "finished_at": row[7],
                }
                for row in rows
            ]
        finally:
            conn.close()

    @app.get("/api/jobs/failed")
    def failed_jobs(run_id: str | None = None):
        conn = connect_db(app.state.db_path)
        init_db(conn)
        try:
            return [
                {
                    "id": row[0],
                    "run_id": row[1],
                    "file_path": row[2],
                    "stage": row[3],
                    "error": row[4],
                    "retry_count": row[5],
                    "status": row[6],
                    "created_at": row[7],
                }
                for row in list_failed_tasks(conn, run_id)
            ]
        finally:
            conn.close()

    @app.post("/api/cache/clear")
    def clear_cache(stage: str | None = None):
        conn = connect_db(app.state.db_path)
        init_db(conn)
        try:
            clear_file_cache(conn, stage)
            return {"status": "cleared", "stage": stage or "all"}
        finally:
            conn.close()

    @app.get("/api/documents")
    def documents(limit: int = Query(30, ge=1, le=200), offset: int = Query(0, ge=0)):
        conn = connect_db(app.state.db_path)
        init_db(conn)
        try:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT file_name, file_path, category, subcategory, risk_level,
                       ocr_status, recommend_confidence, updated_at
                FROM documents
                ORDER BY updated_at DESC, id DESC
                LIMIT ? OFFSET ?
            """, (limit, offset))
            return [
                {
                    "file_name": row[0],
                    "file_path": row[1],
                    "category": row[2],
                    "subcategory": row[3],
                    "risk_level": row[4],
                    "ocr_status": row[5],
                    "confidence": row[6],
                    "updated_at": row[7],
                }
                for row in cursor.fetchall()
            ]
        finally:
            conn.close()

    @app.get("/api/plan")
    def plan(path: str = "classification_results/sort_plan.jsonl", limit: int = Query(100, ge=1, le=1000)):
        try:
            plan_path = ensure_allowed_path(path, load_policy(), "整理计划")
            items = load_sort_plan(str(plan_path))
            return {
                "path": str(plan_path),
                "total": len(items),
                "items": items[:limit],
                "stats": plan_stats(items),
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/plan/stats")
    def get_plan_stats(path: str = "classification_results/sort_plan.jsonl"):
        try:
            plan_path = ensure_allowed_path(path, load_policy(), "整理计划")
            return plan_stats(load_sort_plan(str(plan_path)))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/plan/edit")
    def edit_plan(payload: PlanEdit):
        try:
            plan_path = ensure_allowed_path(payload.plan_path, load_policy(), "整理计划")
            # 工作台里的手动修改不能只改计划文件，也要写入反馈表，后面分类才会越来越贴合用户。
            path, _entries, edited = edit_plan_entry(
                str(plan_path),
                payload.source,
                payload.category,
                payload.subcategory,
                payload.target_path,
                None,
            )
            conn = connect_db(app.state.db_path)
            init_db(conn)
            try:
                save_user_feedback(conn, {
                    "file_path": edited.get("source_path", ""),
                    "content_hash": edited.get("source_hash", ""),
                    "old_category": edited.get("category", ""),
                    "old_subcategory": edited.get("subcategory", ""),
                    "new_category": edited.get("new_category", ""),
                    "new_subcategory": edited.get("new_subcategory", ""),
                    "new_target_path": edited.get("new_target_path", ""),
                    "feedback_type": "web_edit_decision",
                    "reason": "工作台手动修改整理计划",
                })
            finally:
                conn.close()
            return {"status": "updated", "path": str(path), "edited": edited}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/plan/approve-batch")
    def approve_batch(payload: BatchApprove):
        try:
            plan_path = ensure_allowed_path(payload.plan_path, load_policy(), "整理计划")
            items = load_sort_plan(str(plan_path))
            source_set = {item.lower() for item in (payload.sources or []) if item}
            approved = 0
            for item in items:
                source = str(item.get("source_path", ""))
                if source_set and not any(match in source.lower() for match in source_set):
                    continue
                # 批量确认只取消复核标记，不直接执行移动，真正落盘还要走 apply。
                item["review_required"] = False
                if item.get("target_policy") == "review":
                    item["target_policy"] = "normal"
                item["status"] = "planned"
                approved += 1
            write_plan_jsonl(plan_path, items)
            return {"status": "approved", "count": approved, "path": str(plan_path)}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/plan/drop")
    def drop_plan(payload: PlanDrop):
        try:
            plan_path = ensure_allowed_path(payload.plan_path, load_policy(), "整理计划")
            sources = [source for source in (payload.sources or []) if source]
            if payload.source:
                sources.append(payload.source)
            sources = list(dict.fromkeys(sources))
            if not sources:
                raise ValueError("需要提供 source 或 sources")
            conn = connect_db(app.state.db_path)
            init_db(conn)
            try:
                edited_items = []
                path = plan_path
                for source in sources:
                    target_path = build_drop_target(str(plan_path), source, payload.category, payload.subcategory or "待确认")
                    path, _entries, edited = edit_plan_entry(
                        str(plan_path),
                        source,
                        payload.category,
                        payload.subcategory or "待确认",
                        target_path,
                        None,
                    )
                    save_user_feedback(conn, {
                        "file_path": edited.get("source_path", ""),
                        "content_hash": edited.get("source_hash", ""),
                        "old_category": edited.get("category", ""),
                        "old_subcategory": edited.get("subcategory", ""),
                        "new_category": edited.get("new_category", ""),
                        "new_subcategory": edited.get("new_subcategory", ""),
                        "new_target_path": edited.get("new_target_path", ""),
                        "feedback_type": "web_drag_drop",
                        "reason": "工作台拖拽修正整理计划",
                    })
                    edited_items.append(edited)
            finally:
                conn.close()
            return {"status": "updated", "path": str(path), "count": len(edited_items), "edited": edited_items}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/plan/apply")
    def apply_plan(payload: PlanApply):
        try:
            plan_path = ensure_allowed_path(payload.plan_path, load_policy(), "整理计划")
            report_dir = payload.report_dir or str(plan_path.parent)
            report_root = ensure_allowed_path(report_dir, load_policy(), "执行报告目录")
            reports = apply_sort_plan(str(plan_path), move=payload.move, report_dir=str(report_root), staging=payload.staging)
            return {
                "status": "applied",
                "count": len(reports),
                "copied": sum(1 for item in reports if item.get("status") == "copied"),
                "moved": sum(1 for item in reports if item.get("status") == "moved"),
                "failed": sum(1 for item in reports if item.get("status") in {"failed", "preflight_failed"}),
                "report_path": str(report_root / "apply_report.jsonl"),
                "reports": reports[:100],
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/plan/undo")
    def undo_plan(payload: UndoApply):
        try:
            report_path = ensure_allowed_path(payload.apply_report_path, load_policy(), "执行报告")
            report_dir = payload.report_dir or str(report_path.parent)
            report_root = ensure_allowed_path(report_dir, load_policy(), "回滚报告目录")
            reports = undo_apply_report(str(report_path), report_dir=str(report_root))
            return {
                "status": "undone",
                "count": len(reports),
                "failed": sum(1 for item in reports if item.get("status") == "failed"),
                "report_path": str(report_root / "undo_report.jsonl"),
                "reports": reports[:100],
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/watch/events")
    def watch_events(output: str = "classification_results", limit: int = Query(50, ge=1, le=500)):
        try:
            output_root = ensure_allowed_path(output, load_policy(), "监听输出目录")
            path = output_root / "watch_events.jsonl"
            if not path.exists():
                return []
            lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
            events = []
            for line in lines:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            return events
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/feedback/preferences")
    def preferences():
        conn = connect_db(app.state.db_path)
        init_db(conn)
        try:
            return feedback_preferences(conn)
        finally:
            conn.close()

    @app.post("/api/feedback/export")
    def export_feedback(payload: PreferenceTransfer):
        try:
            output_path = ensure_allowed_path(payload.path or "classification_results/preferences_export.json", load_policy(), "偏好导出路径")
            conn = connect_db(app.state.db_path)
            init_db(conn)
            try:
                return export_preferences(conn, str(output_path))
            finally:
                conn.close()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/feedback/import")
    def import_feedback(payload: PreferenceTransfer):
        if not payload.path:
            raise HTTPException(status_code=400, detail="需要提供 path")
        try:
            input_path = ensure_allowed_path(payload.path, load_policy(), "偏好导入路径")
            conn = connect_db(app.state.db_path)
            init_db(conn)
            try:
                return import_preferences(conn, str(input_path))
            finally:
                conn.close()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/queue")
    def queue():
        return list_jobs()

    @app.post("/api/queue")
    def queue_add(payload: QueueRequest):
        allowed_actions = {"scan", "plan", "apply-plan", "publish-staging", "cache-clear", "audit-report", "index-build", "retry-failed"}
        if payload.action not in allowed_actions:
            raise HTTPException(status_code=400, detail="未知队列动作")
        return enqueue_job(
            payload.action,
            payload={},
            run_at=payload.run_at,
            interval_minutes=payload.interval_minutes,
            priority=payload.priority,
            max_attempts=payload.max_attempts,
            retry_delay_seconds=payload.retry_delay_seconds,
        )

    @app.post("/api/queue/{job_id}")
    def queue_update(job_id: str, payload: QueueAction):
        try:
            return update_job(job_id, payload.action)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/queue/history")
    def queue_history(limit: int = Query(100, ge=1, le=500)):
        return load_history(limit)

    @app.get("/api/queue/scheduler")
    def queue_scheduler():
        return scheduler_status()

    @app.post("/api/index/build")
    def build_index(index_dir: str = "classification_results"):
        try:
            from index_manager import build_persistent_index

            conn = connect_db(app.state.db_path)
            init_db(conn)
            try:
                return build_persistent_index(conn, index_dir=str(ensure_allowed_path(index_dir, load_policy(), "索引目录")))
            finally:
                conn.close()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/index/status")
    def get_index_status(index_dir: str = "classification_results"):
        try:
            from index_manager import index_status

            return index_status(str(ensure_allowed_path(index_dir, load_policy(), "索引目录")))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/search")
    def search(
        q: str,
        limit: int = Query(10, ge=1, le=50),
        risk: str | None = None,
        category: str | None = None,
        policy: str | None = None,
        ext: str | None = None,
        ocr_status: str | None = None,
        quality: str | None = None,
        source: str | None = None,
        review: bool | None = None,
        use_index: bool | None = None,
        rerank: bool | None = None,
        group_by_document: bool | None = None,
    ):
        kb = (load_policy().get("knowledge_base") or {})
        from policy_engine import expand_policy_path

        filters = {
            "risk": risk,
            "category": category,
            "policy": policy,
            "ext": ext,
            "ocr_status": ocr_status,
            "quality": quality,
            "source": source,
            "review": review,
        }
        effective_use_index = bool(kb.get("auto_use_persistent_index", True)) if use_index is None else use_index
        rows = []
        if effective_use_index:
            from index_manager import search_persistent_index

            rows = search_persistent_index(
                q,
                top_k=limit,
                model_name=kb.get("embedding_model"),
                filters=filters,
                index_dir=str(expand_policy_path(kb.get("index_dir") or "data")),
                rerank=rerank,
                group_by_document=group_by_document,
            )
        if rows:
            return rows

        conn = connect_db(app.state.db_path)
        init_db(conn)
        try:
            from semantic_search import semantic_search

            return semantic_search(
                conn,
                q,
                top_k=limit,
                model_name=kb.get("embedding_model"),
                filters=filters,
                rerank=rerank,
                group_by_document=group_by_document,
            )
        finally:
            conn.close()

    @app.get("/api/file")
    def read_allowed_file(path: str):
        try:
            allowed = ensure_allowed_path(path, load_policy(), "读取文件")
            if not allowed.exists() or not allowed.is_file():
                raise FileNotFoundError(str(allowed))
            return FileResponse(str(allowed))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/preview")
    def preview_file(path: str):
        try:
            allowed = ensure_allowed_path(path, load_policy(), "预览文件")
            if not allowed.exists() or not allowed.is_file():
                raise FileNotFoundError(str(allowed))
            suffix = allowed.suffix.lower()
            size = allowed.stat().st_size
            if suffix in IMAGE_EXTENSIONS:
                return preview_payload(allowed, "image", size, "")
            if suffix in VIDEO_EXTENSIONS:
                from extractors import extract_text

                text = extract_text(allowed)
                profile_summary = load_video_profile_summary(app.state.db_path, str(allowed))
                if profile_summary:
                    text = f"{profile_summary}\n\n{text}"
                return preview_payload(allowed, "video", size, text[:TEXT_PREVIEW_LIMIT])
            if suffix == ".pdf":
                return preview_payload(allowed, "pdf", size, "")
            from extractors import extract_text

            text = extract_text(allowed)
            if not text:
                text = "该文件暂不支持文本预览，可通过文件路径在本机打开。"
            return preview_payload(allowed, "text", size, text[:TEXT_PREVIEW_LIMIT])
        except FileNotFoundError as exc:
            return JSONResponse(
                {
                    "detail": f"文件不存在或已被移动：{exc}",
                    "hint": "数据库里还有这条记录，但源文件可能已经被清理、移动或所在临时目录已失效。",
                    "path": path,
                },
                status_code=404,
            )
        except ValueError as exc:
            return JSONResponse(
                {
                    "detail": str(exc),
                    "hint": "该文件不在 allowed_roots 中。可以把文件复制到允许目录，或用 policy add-root 加入该文件所在目录。",
                    "path": path,
                    "suggested_root": str(Path(path).parent.resolve(strict=False)),
                },
                status_code=403,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/audit/latest")
    def latest_audit(output: str = "classification_results"):
        try:
            output_root = ensure_allowed_path(output, load_policy(), "审计目录")
            audit_path = output_root / "audit_report.md"
            if not audit_path.exists():
                return {"exists": False, "content": ""}
            return {"exists": True, "content": audit_path.read_text(encoding="utf-8")}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


app = create_app()


def plan_stats(items: list[dict]) -> dict:
    from collections import Counter

    policies = Counter(str(item.get("target_policy") or "normal") for item in items)
    risks = Counter(str(item.get("risk_level") or "none") for item in items)
    categories = Counter(str(item.get("category") or "未分类") for item in items)
    review_required = sum(1 for item in items if str(item.get("review_required")).lower() in {"true", "1", "yes"})
    return {
        "total": len(items),
        "review_required": review_required,
        "policies": [{"label": key, "count": value} for key, value in policies.most_common()],
        "risks": [{"label": key, "count": value} for key, value in risks.most_common()],
        "categories": [{"label": key, "count": value} for key, value in categories.most_common(20)],
    }


def write_plan_jsonl(path: Path, items: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def preview_payload(path: Path, preview_type: str, size: int, content: str) -> dict:
    return {
        "path": str(path),
        "name": path.name,
        "extension": path.suffix.lower(),
        "size": size,
        "preview_type": preview_type,
        "file_url": "/api/file?" + urlencode({"path": str(path)}),
        "content": content,
    }


def load_video_profile_summary(db_path: str, file_path: str) -> str:
    conn = connect_db(db_path)
    init_db(conn)
    try:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT file_profiles.profile_json
        FROM documents
        JOIN file_profiles ON file_profiles.document_id = documents.id
        WHERE documents.file_path = ?
        ORDER BY file_profiles.updated_at DESC
        LIMIT 1
        """, (file_path,))
        row = cursor.fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        return ""
    try:
        profile = json.loads(row[0])
    except json.JSONDecodeError:
        return ""
    video = profile.get("video_understanding") or {}
    return video.get("summary") or ""


def subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["FILE_SORTER_PYTHON"] = sys.executable
    return env


def python_command(db_path: str, *args: str) -> list[str]:
    return [sys.executable, str(MAIN_SCRIPT), "--db", db_path, *args]


def redact_command(args: list[str]) -> list[str]:
    redacted = list(args)
    for index, value in enumerate(redacted[:-1]):
        if value == "--password":
            redacted[index + 1] = "******"
    return redacted


def common_model_args(payload: WorkbenchAction) -> list[str]:
    args = ["--ocr-engine", payload.ocr_engine, "--video-analysis", payload.video_analysis]
    if payload.no_llm:
        args.append("--no-llm")
    if payload.incremental:
        args.append("--incremental")
    if payload.diagnostic_reports:
        args.append("--diagnostic-reports")
    if payload.extract_archives:
        args.append("--extract-archives")
    return args


def video_strength_env(strength: str) -> dict[str, str]:
    presets = {
        "fast": {"AI_SORTER_VIDEO_FRAMES": "2", "AI_SORTER_VIDEO_FRAME_INTERVAL": "60", "AI_SORTER_AUDIO_MAX_SECONDS": "120"},
        "balanced": {"AI_SORTER_VIDEO_FRAMES": "4", "AI_SORTER_VIDEO_FRAME_INTERVAL": "30", "AI_SORTER_AUDIO_MAX_SECONDS": "600"},
        "accurate": {"AI_SORTER_VIDEO_FRAMES": "6", "AI_SORTER_VIDEO_FRAME_INTERVAL": "15", "AI_SORTER_AUDIO_MAX_SECONDS": "1200"},
        "max": {"AI_SORTER_VIDEO_FRAMES": "8", "AI_SORTER_VIDEO_FRAME_INTERVAL": "5", "AI_SORTER_AUDIO_MAX_SECONDS": "3600"},
    }
    env = subprocess_env()
    env.update(presets.get(strength, presets["balanced"]))
    return env


def build_workbench_command(payload: WorkbenchAction, default_db_path: str) -> dict:
    db_path = payload.db_path or default_db_path
    output_dir = payload.output_dir or "classification_results"
    classified_dir = payload.classified_dir or "classified_output"
    input_dir = payload.input_dir or str(PROJECT_ROOT)
    index_dir = payload.index_dir or output_dir
    action = payload.action
    env = video_strength_env(payload.video_strength)
    timeout = 300

    if action == "doctor":
        args = python_command(db_path, "doctor")
    elif action == "scan":
        args = python_command(db_path, "scan", input_dir, "--output", output_dir, *common_model_args(payload))
        timeout = 900
    elif action == "plan":
        args = python_command(db_path, "plan", input_dir, "--output", output_dir, "--classified-output", classified_dir, "--min-confidence", str(payload.min_confidence), *common_model_args(payload))
        timeout = 1200
    elif action == "apply":
        plan_path = payload.plan_path or "classification_results/sort_plan.jsonl"
        args = python_command(db_path, "apply", plan_path, "--report-dir", output_dir)
        if payload.staging:
            args.append("--staging")
        if payload.move:
            args.append("--move")
        timeout = 900
    elif action == "index-build":
        args = python_command(db_path, "index", "build", "--index-dir", index_dir)
        timeout = 900
    elif action == "index-status":
        args = python_command(db_path, "index", "status", "--index-dir", index_dir)
    elif action == "cache-clear":
        args = python_command(db_path, "cache", "clear")
    elif action == "audit-report":
        args = python_command(db_path, "audit", "--output", output_dir)
    elif action == "retry-failed":
        args = python_command(db_path, "retry-failed")
        timeout = 900
    elif action == "install-dependencies":
        if not INSTALL_SCRIPT.exists():
            raise FileNotFoundError(str(INSTALL_SCRIPT))
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALL_SCRIPT)]
        timeout = 1800
    elif action == "start-ollama":
        if not OLLAMA_SCRIPT.exists():
            raise FileNotFoundError(str(OLLAMA_SCRIPT))
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(OLLAMA_SCRIPT)]
        timeout = 120
    elif action == "vault-encrypt":
        if not payload.source or not payload.password:
            raise ValueError("加密需要 source 和 password")
        args = python_command(db_path, "vault", "encrypt", payload.source, "--password", payload.password, "--output-dir", payload.output_path or output_dir)
        if payload.delete_original:
            args.append("--delete-original")
        timeout = 900
    elif action == "vault-decrypt":
        if not payload.source or not payload.password:
            raise ValueError("解密需要 source 和 password")
        args = python_command(db_path, "vault", "decrypt", payload.source, "--password", payload.password, "--output-dir", payload.output_path or output_dir)
        if payload.overwrite:
            args.append("--overwrite")
        timeout = 900
    elif action == "clear-output-files":
        root = ensure_allowed_path(output_dir, load_policy(), "结果输出目录")
        deleted = []
        for name in GENERATED_OUTPUT_FILES:
            path = root / name
            if path.exists() and path.is_file():
                path.unlink()
                deleted.append(str(path))
        return {"args": ["clear-output-files"], "display_args": ["clear-output-files"], "env": env, "timeout": 1, "direct": {"deleted": deleted}}
    else:
        raise ValueError(f"未知工作台动作：{action}")
    return {"args": args, "display_args": args, "env": env, "timeout": timeout}


def build_drop_target(plan_path: str, source_match: str, category: str, subcategory: str) -> str:
    from organizer import sanitize_path_part

    entries = load_sort_plan(plan_path)
    for item in entries:
        if source_match.lower() in str(item.get("source_path", "")).lower():
            root = Path(item.get("classified_output") or Path(plan_path).parent)
            source = Path(item.get("source_path", ""))
            return str(root / sanitize_path_part(category) / sanitize_path_part(subcategory) / source.name)
    raise ValueError(f"未找到匹配源文件：{source_match}")
