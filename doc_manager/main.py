"""命令行主入口，项目的大部分扫描、整理、服务和自动化流程都从这里调度。"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from archive_extractor import prepare_archive_scan_root
from classifier import reset_classification_records, write_classification_record
from audit_report import write_audit_reports
from cache_manager import build_cache_identity, load_cached_classification, save_cached_classification
from category_registry import normalize_category_with_db
from database import (
    cache_stats,
    clear_file_cache,
    connect_db,
    create_processing_run,
    finish_processing_run,
    init_db,
    list_category_aliases,
    list_failed_tasks,
    list_documents,
    list_processing_runs,
    mark_failed_task_retried,
    record_failed_task,
    save_category_alias,
    save_classification_decision,
    save_document,
    save_file_profile,
    save_user_feedback,
)
from decision_engine import apply_consistency, make_decision
from diagnostics import collect_diagnostics
from evaluation import evaluate_cases, load_eval_cases, write_evaluation_outputs
from feedback_learner import apply_feedback
from file_types import DOCUMENT_EXTS, IMAGE_EXTS, SUPPORTED_EXTS, VIDEO_EXTS
from llm_recommender import DEFAULT_LLM_MODEL, DEFAULT_VISION_MODEL, fallback_recommendation, recommend_document, recommend_image
from organizer import apply_sort_plan, build_sort_plan_entry, undo_apply_report, write_sort_plan
from output_paths import classification_detail_dir, diagnostic_output_dir
from preference_portability import export_preferences, import_preferences
from profile_builder import build_file_profile
from profile_reports import write_profile_reports
from relation_detector import detect_relations
from review_manager import approve_review_plan, build_review_plan, edit_plan_entry
from run_report import RunStats, write_run_report
from text_utils import clean_text, split_text


RESULT_MARKERS = {"classification_results.csv", "classification_results.jsonl"}


def configure_console_encoding() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def policy_video_mode(default: str = "keyframes") -> str:
    try:
        from policy_engine import load_policy

        mode = ((load_policy().get("video_analysis") or {}).get("mode") or default).lower()
    except Exception:
        mode = default
    return mode if mode in {"off", "metadata", "keyframes", "full"} else default


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            data = f.read(1024 * 1024)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


def scan_files(root: Path, excluded_roots: set[Path] | None = None):
    excluded_roots = {path.resolve() for path in (excluded_roots or set())}
    for path in root.rglob("*"):
        resolved = path.resolve()
        if any(resolved == excluded or excluded in resolved.parents for excluded in excluded_roots):
            continue
        if is_generated_result_path(path, root):
            continue
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTS:
            yield path


def exclude_generated_roots(scan_root: Path, *candidates: Path) -> set[Path]:
    scan_root = scan_root.resolve(strict=False)
    excluded = set()
    for candidate in candidates:
        resolved = candidate.resolve(strict=False)
        if resolved != scan_root and scan_root in resolved.parents:
            excluded.add(resolved)
    return excluded


def is_generated_result_path(path: Path, root: Path) -> bool:
    for parent in (path.parent, *path.parents):
        if parent == root.parent:
            break
        if any((parent / marker).exists() for marker in RESULT_MARKERS):
            return True
    return False


def build_image_index_text(recommendation: dict) -> str:
    return "\n".join([
        recommendation.get("content_type", ""),
        recommendation.get("category", ""),
        recommendation.get("subcategory", ""),
        " ".join(recommendation.get("tags", [])),
        recommendation.get("reason", ""),
    ]).strip()


def build_video_index_text(recommendation: dict) -> str:
    return "\n".join([
        recommendation.get("content_type", ""),
        recommendation.get("category", ""),
        recommendation.get("subcategory", ""),
        " ".join(recommendation.get("tags", [])),
        recommendation.get("reason", ""),
    ]).strip()


def video_aggregate_recommendation(path: Path, profile: dict) -> dict | None:
    video_understanding = profile.get("video_understanding") or {}
    aggregate = video_understanding.get("aggregate") or {}
    category = str(aggregate.get("category") or "").strip()
    subcategory = str(aggregate.get("subcategory") or "").strip()
    valid_frames = int(aggregate.get("valid_frames") or 0)
    if not category or not subcategory or valid_frames <= 0:
        return None

    try:
        confidence = float(aggregate.get("average_confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    if confidence <= 0:
        return None

    tags = [str(tag).strip() for tag in (aggregate.get("tags") or []) if str(tag).strip()]
    if not tags:
        tags = ["视频", path.suffix.lower().lstrip(".") or "未知格式"]

    return {
        "content_type": "视频",
        "category": category,
        "subcategory": subcategory,
        "tags": tags[:8],
        "suggested_path": f"/{category}/{subcategory}/",
        "confidence": round(max(0.0, min(1.0, confidence)), 2),
        "reason": f"视频关键帧视觉识别给出主类别：{category}/{subcategory}，有效关键帧 {valid_frames} 个。",
        "method": "video_vision_aggregate",
    }


def recommendation_confidence(recommendation: dict) -> float:
    try:
        return float(recommendation.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def should_use_video_aggregate(recommendation: dict, video_recommendation: dict) -> tuple[bool, str]:
    method = str(recommendation.get("method") or "")
    text_confidence = recommendation_confidence(recommendation)
    video_confidence = recommendation_confidence(video_recommendation)
    if method.startswith("metadata_fallback"):
        return True, "文本模型回退"
    if video_confidence >= 0.65 and video_confidence >= text_confidence + 0.2:
        return True, f"视频关键帧置信度 {video_confidence:.2f} 明显高于文本分类 {text_confidence:.2f}"
    if text_confidence < 0.45 and video_confidence >= 0.55:
        return True, f"文本分类置信度较低 {text_confidence:.2f}，视频关键帧置信度 {video_confidence:.2f} 更可靠"
    return False, ""


def repair_video_fallback_recommendation(path: Path, recommendation: dict, profile: dict) -> dict:
    if path.suffix.lower() not in VIDEO_EXTS:
        return recommendation
    video_recommendation = video_aggregate_recommendation(path, profile)
    if not video_recommendation:
        return recommendation
    should_replace, replace_reason = should_use_video_aggregate(recommendation, video_recommendation)
    if not should_replace:
        return recommendation
    old_reason = recommendation.get("reason") or ""
    old_category = recommendation.get("category") or ""
    old_subcategory = recommendation.get("subcategory") or ""
    video_recommendation["reason"] = (
        f"{video_recommendation['reason']}；覆盖原因：{replace_reason}；"
        f"原分类：{old_category}/{old_subcategory}；原原因：{old_reason}"
    ).strip("；")
    return video_recommendation


def build_file_info(path: Path, text: str, recommendation: dict, profile: dict | None = None) -> dict:
    stat = path.stat()
    profile = profile or {}
    sensitive = profile.get("sensitive") or {}
    return {
        "file_path": str(path.resolve()),
        "file_name": path.name,
        "file_ext": path.suffix.lower(),
        "file_size": stat.st_size,
        "modified_time": stat.st_mtime,
        "content_hash": profile.get("content_hash") or file_hash(path),
        "text_length": len(text),
        "preview": text[:200],
        "content_type": recommendation["content_type"],
        "category": recommendation["category"],
        "subcategory": recommendation["subcategory"],
        "classify_method": recommendation["method"],
        "classify_confidence": recommendation["confidence"],
        "classify_reason": recommendation["reason"],
        "tags": json.dumps(recommendation["tags"], ensure_ascii=False),
        "suggested_path": recommendation["suggested_path"],
        "recommend_confidence": recommendation["confidence"],
        "recommend_reason": recommendation["reason"],
        "recommend_method": recommendation["method"],
        "risk_level": sensitive.get("risk_level") or recommendation.get("risk_level") or "none",
        "ocr_status": profile.get("ocr_status", ""),
        "ocr_confidence": profile.get("ocr_confidence", 0.0),
    }


def enrich_recommendation_with_profile(recommendation: dict, profile: dict) -> dict:
    sensitive = profile.get("sensitive") or {}
    quality = profile.get("image_quality") or {}
    recommendation = dict(recommendation)
    recommendation["risk_level"] = sensitive.get("risk_level", "none")
    recommendation["sensitive_summary"] = sensitive.get("summary", "")
    recommendation["ocr_status"] = profile.get("ocr_status", "")
    recommendation["ocr_confidence"] = profile.get("ocr_confidence", 0.0)
    recommendation["image_quality_score"] = quality.get("quality_score")
    if recommendation["risk_level"] in {"high", "critical"}:
        recommendation["confidence"] = max(float(recommendation.get("confidence") or 0), 0.85)
        recommendation["reason"] = f"{recommendation.get('reason', '')}；{sensitive.get('summary', '')}".strip("；")
    return recommendation


def classify_path(
    path: Path,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    ocr_engine: str,
    video_analysis: str = "keyframes",
) -> tuple[str, list[str], dict, dict]:
    profile = build_file_profile(
        path,
        ocr_engine=ocr_engine,
        vision_model=vision_model,
        no_llm=no_llm,
        video_analysis=video_analysis,
    )
    text = clean_text(profile.get("profile_text") or profile.get("combined_text") or "")
    ext = path.suffix.lower()

    # 图片要走视觉模型；如果 OCR 抽到了字，也一起塞进上下文，分类会更稳一些。
    if ext in IMAGE_EXTS:
        if no_llm:
            recommendation = fallback_recommendation(path.name, "image")
        else:
            recommendation = recommend_image(path, context_text=text, model=vision_model)
        recommendation = enrich_recommendation_with_profile(recommendation, profile)
        index_text = build_image_index_text(recommendation)
        if text:
            text = clean_text(f"{text}\n\n视觉分类结果：\n{index_text}")
        else:
            text = index_text
        chunks = split_text(text)
        return text, chunks, recommendation, profile

    if no_llm:
        recommendation = fallback_recommendation(path.name, "document")
    else:
        recommendation = recommend_document(path.name, text, model=llm_model)
    # 视频已经在画像阶段做过关键帧视觉识别，不能因为最终文本模型临时失败就丢掉这部分证据。
    recommendation = repair_video_fallback_recommendation(path, recommendation, profile)
    recommendation = enrich_recommendation_with_profile(recommendation, profile)
    if ext in VIDEO_EXTS:
        index_text = build_video_index_text(recommendation)
        if index_text:
            text = clean_text(f"{text}\n\n视频分类结果：\n{index_text}")
    chunks = split_text(text)
    if not text:
        raise ValueError("未提取到文本或画像内容")
    return text, chunks, recommendation, profile


def classify_path_with_cache(
    conn,
    path: Path,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    ocr_engine: str,
    incremental: bool,
    video_analysis: str = "keyframes",
) -> tuple[str, list[str], dict, dict, bool]:
    identity = build_cache_identity(path, ocr_engine, llm_model, vision_model, no_llm, video_analysis)
    cached = load_cached_classification(conn, identity) if incremental else None
    cache_hit = cached is not None
    if cached:
        text, chunks, recommendation, profile = cached
        recommendation = repair_video_fallback_recommendation(path, recommendation, profile)
    else:
        text, chunks, recommendation, profile = classify_path(path, llm_model, vision_model, no_llm, ocr_engine, video_analysis)
        save_cached_classification(conn, identity, text, chunks, recommendation, profile)

    # 缓存只解决“算过没”，用户后来的修正仍然要最后再套一次。
    recommendation = apply_feedback(conn, recommendation, profile, path)
    return text, chunks, recommendation, profile, cache_hit


def save_classification_outputs(
    conn,
    output_dir: str,
    path: Path,
    text: str,
    chunks: list[str],
    recommendation: dict,
    profile: dict | None = None,
    diagnostic_dir: str | Path | None = None,
) -> dict:
    category, subcategory = normalize_category_with_db(
        conn,
        recommendation.get("category", ""),
        recommendation.get("subcategory", ""),
    )
    recommendation = dict(recommendation)
    recommendation["category"] = category
    recommendation["subcategory"] = subcategory
    recommendation["suggested_path"] = f"/{category}/{subcategory}/"
    info = build_file_info(path, text, recommendation, profile=profile)
    document_id = save_document(conn, info, chunks)
    if profile is not None:
        save_file_profile(conn, document_id, profile)
    if recommendation.get("decision_id"):
        save_classification_decision(conn, document_id, recommendation)
    write_classification_record(output_dir, {
        "file_name": info["file_name"],
        "file_path": info["file_path"],
        "content_type": recommendation["content_type"],
        "category": recommendation["category"],
        "subcategory": recommendation["subcategory"],
        "method": recommendation["method"],
        "confidence": recommendation["confidence"],
        "risk_level": recommendation.get("risk_level", "none"),
        "ocr_status": recommendation.get("ocr_status", ""),
        "ocr_confidence": recommendation.get("ocr_confidence", ""),
        "tags": "、".join(recommendation["tags"]),
        "suggested_path": recommendation["suggested_path"],
        "reason": recommendation["reason"],
    }, detail_dir=classification_detail_dir(diagnostic_dir))
    return info


def run_scan(
    folder: str,
    db_path: str,
    output_dir: str,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    ocr_engine: str,
    incremental: bool,
    video_analysis: str = "keyframes",
    diagnostic_reports: bool = False,
    extract_archives: bool = False,
):
    root = Path(folder)

    if not root.exists() or not root.is_dir():
        print("路径不存在或不是文件夹")
        return

    output_root = Path(output_dir)
    if not output_root.is_absolute():
        output_root = Path.cwd() / output_root
    excluded_roots = exclude_generated_roots(root, output_root)
    scan_root, excluded_roots, archive_stats = prepare_archive_scan_root(root, output_root, excluded_roots, enabled=extract_archives)
    reset_classification_records(output_dir)

    conn = connect_db(db_path)
    init_db(conn)
    run_id = create_processing_run(conn, "scan", str(root.resolve()), output_dir, config={
        "llm_model": llm_model,
        "vision_model": vision_model,
        "ocr_engine": ocr_engine,
        "no_llm": no_llm,
        "incremental": incremental,
        "video_analysis": video_analysis,
        "extract_archives": extract_archives,
        "archive_stats": archive_stats,
    })
    stats = RunStats(run_id=run_id, command="scan")
    diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)

    total = 0
    success = 0
    profiles = []

    if extract_archives:
        print(f"压缩包解压：发现 {archive_stats['archives_found']} 个，成功 {archive_stats['archives_extracted']} 个，失败 {archive_stats['archives_failed']} 个")
        print(f"解压扫描目录：{archive_stats['extract_root']}")
        for error in archive_stats.get("errors", [])[:10]:
            print(f"[解压失败] {error}")

    for path in list(scan_files(scan_root, excluded_roots)):
        total += 1
        stats.total += 1
        try:
            text, chunks, recommendation, profile, cache_hit = classify_path_with_cache(
                conn,
                path,
                llm_model,
                vision_model,
                no_llm,
                ocr_engine,
                incremental,
                video_analysis,
            )
            recommendation = make_decision(recommendation, profile)
            save_classification_outputs(conn, output_dir, path, text, chunks, recommendation, profile, diagnostic_dir)
            profiles.append(profile)

            success += 1
            stats.mark_success(cache_hit=cache_hit)
            print(f"[成功] {path.name} | {len(text)} 字 | {len(chunks)} 块")
            print(f"缓存：{'命中' if cache_hit else '未命中'}")
            print(f"类型：{recommendation['content_type']}")
            print(f"文件：{path.name}")
            print(f"分类：{recommendation['category']}")
            print(f"子类：{recommendation['subcategory']}")
            print(f"标签：{'、'.join(recommendation['tags'])}")
            print(f"建议路径：{recommendation['suggested_path']}")
            print(f"置信度：{recommendation['confidence']:.2f}")
            print(f"敏感风险：{recommendation.get('risk_level', 'none')}")
            print(f"OCR：{recommendation.get('ocr_status', '')} | {recommendation.get('ocr_confidence', '')}")
            print(f"原因：{recommendation['reason']}")
            print("-" * 60)

        except Exception as e:
            stats.mark_failed(str(path.resolve()), "scan", str(e))
            record_failed_task(conn, run_id, str(path.resolve()), "scan", str(e))
            print(f"[失败] {path.name} | {e}")

    report_paths = write_profile_reports(str(diagnostic_dir), profiles) if diagnostic_dir else None
    run_paths = write_run_report(str(diagnostic_dir), stats) if diagnostic_dir else None
    finish_processing_run(conn, run_id, "failed" if stats.failed else "success")
    conn.close()
    print(f"扫描完成：共发现 {total} 个文档，成功处理 {success} 个")
    print(f"分类结果已记录到：{Path(output_dir).resolve()}")
    if diagnostic_dir and report_paths and run_paths:
        print(f"诊断报告目录：{diagnostic_dir.resolve()}")
        print(f"画像报告：{report_paths['profile_report'].resolve()}")
        print(f"运行报告：{run_paths['run'].resolve()}")
    else:
        print("诊断报告：未生成（可加 --diagnostic-reports 开启）")


def run_plan(
    folder: str,
    db_path: str,
    output_dir: str,
    classified_output: str,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    min_confidence: float,
    ocr_engine: str,
    incremental: bool,
    video_analysis: str = "keyframes",
    diagnostic_reports: bool = False,
    extract_archives: bool = False,
):
    root = Path(folder)

    if not root.exists() or not root.is_dir():
        print("路径不存在或不是文件夹")
        return

    output_root = Path(output_dir)
    if not output_root.is_absolute():
        output_root = Path.cwd() / output_root
    classified_root = Path(classified_output)
    if not classified_root.is_absolute():
        classified_root = Path.cwd() / classified_root
    excluded_roots = exclude_generated_roots(root, output_root, classified_root)
    scan_root, excluded_roots, archive_stats = prepare_archive_scan_root(root, output_root, excluded_roots, enabled=extract_archives)
    reset_classification_records(output_dir)

    conn = connect_db(db_path)
    init_db(conn)
    run_id = create_processing_run(conn, "plan", str(root.resolve()), output_dir, str(classified_root), {
        "llm_model": llm_model,
        "vision_model": vision_model,
        "ocr_engine": ocr_engine,
        "no_llm": no_llm,
        "incremental": incremental,
        "min_confidence": min_confidence,
        "video_analysis": video_analysis,
        "extract_archives": extract_archives,
        "archive_stats": archive_stats,
    })
    stats = RunStats(run_id=run_id, command="plan")
    diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)

    total = 0
    success = 0
    classified_items = []

    if extract_archives:
        print(f"压缩包解压：发现 {archive_stats['archives_found']} 个，成功 {archive_stats['archives_extracted']} 个，失败 {archive_stats['archives_failed']} 个")
        print(f"解压扫描目录：{archive_stats['extract_root']}")
        for error in archive_stats.get("errors", [])[:10]:
            print(f"[解压失败] {error}")

    for path in list(scan_files(scan_root, excluded_roots)):
        total += 1
        stats.total += 1
        try:
            text, chunks, recommendation, profile, cache_hit = classify_path_with_cache(
                conn,
                path,
                llm_model,
                vision_model,
                no_llm,
                ocr_engine,
                incremental,
                video_analysis,
            )
            classified_items.append({
                "path": path,
                "text": text,
                "chunks": chunks,
                "recommendation": recommendation,
                "profile": profile,
                "cache_hit": cache_hit,
            })

        except Exception as e:
            stats.mark_failed(str(path.resolve()), "classify", str(e))
            record_failed_task(conn, run_id, str(path.resolve()), "classify", str(e))
            print(f"[失败] {path.name} | {e}")

    relations = detect_relations(classified_items)
    decisions = []
    for item in classified_items:
        decision = make_decision(
            item["recommendation"],
            item["profile"],
            relations.get(item["path"], {}),
        )
        item["decision"] = decision
        decisions.append(decision)
    decisions = apply_consistency(decisions)

    plan_entries = []
    planned_destinations = set()
    profiles = []
    for item, decision in zip(classified_items, decisions):
        try:
            path = item["path"]
            info = save_classification_outputs(conn, output_dir, path, item["text"], item["chunks"], decision, item["profile"], diagnostic_dir)
            entry = build_sort_plan_entry(
                path,
                classified_root,
                decision,
                info["content_hash"],
                min_confidence,
                planned_destinations,
                default_action="copy",
            )
            plan_entries.append(entry)
            profiles.append(item["profile"])
            success += 1
            stats.mark_success(cache_hit=bool(item.get("cache_hit")))

            print(f"[计划] {path.name}")
            print(f"缓存：{'命中' if item.get('cache_hit') else '未命中'}")
            print(f"分类：{entry['category']} / {entry['subcategory']} | 置信度 {entry['confidence']:.2f}")
            print(f"策略：{entry.get('target_policy', 'normal')} | 关系：{entry.get('relation_type', '')}")
            print(f"风险：{entry.get('risk_level', 'none')} | OCR：{entry.get('ocr_status', '')}")
            print(f"目标：{entry['target_path']}")
            print("-" * 60)
        except Exception as e:
            stats.mark_failed(str(item["path"].resolve()), "plan", str(e))
            record_failed_task(conn, run_id, str(item["path"].resolve()), "plan", str(e))
            print(f"[失败] {item['path'].name} | {e}")

    jsonl_path, csv_path = write_sort_plan(output_dir, plan_entries)
    report_paths = write_profile_reports(str(diagnostic_dir), profiles) if diagnostic_dir else None
    run_paths = write_run_report(str(diagnostic_dir), stats) if diagnostic_dir else None
    finish_processing_run(conn, run_id, "failed" if stats.failed else "success")
    conn.close()
    print(f"计划生成完成：共发现 {total} 个文件，成功计划 {success} 个")
    print(f"JSONL 计划：{jsonl_path.resolve()}")
    print(f"CSV 计划：{csv_path.resolve()}")
    if diagnostic_dir and report_paths and run_paths:
        print(f"诊断报告目录：{diagnostic_dir.resolve()}")
        print(f"画像报告：{report_paths['profile_report'].resolve()}")
        print(f"运行报告：{run_paths['run'].resolve()}")
    else:
        print("诊断报告：未生成（可加 --diagnostic-reports 开启）")


def run_profile(
    folder: str,
    output_dir: str,
    ocr_engine: str,
    vision_model: str = DEFAULT_VISION_MODEL,
    no_llm: bool = False,
    video_analysis: str = "keyframes",
    diagnostic_reports: bool = False,
):
    root = Path(folder)
    if not root.exists() or not root.is_dir():
        print("路径不存在或不是文件夹")
        return

    output_root = Path(output_dir)
    if not output_root.is_absolute():
        output_root = Path.cwd() / output_root
    profiles = []
    total = 0
    for path in list(scan_files(root, exclude_generated_roots(root, output_root))):
        total += 1
        try:
            profile = build_file_profile(path, ocr_engine=ocr_engine, vision_model=vision_model, no_llm=no_llm, video_analysis=video_analysis)
            profiles.append(profile)
            print(f"[画像] {path.name} | OCR {profile.get('ocr_status')} | 风险 {(profile.get('sensitive') or {}).get('risk_level')}")
        except Exception as exc:
            print(f"[失败] {path.name} | {exc}")
    diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)
    print(f"画像生成完成：共发现 {total} 个文件，成功 {len(profiles)} 个")
    if diagnostic_dir:
        report_paths = write_profile_reports(str(diagnostic_dir), profiles)
        print(f"诊断报告目录：{diagnostic_dir.resolve()}")
        print(f"画像报告：{report_paths['profile_report'].resolve()}")
    else:
        print("诊断报告：未生成（可加 --diagnostic-reports 开启）")


def run_apply(plan_path: str, move: bool, report_dir: str | None, staging: bool = False):
    reports = apply_sort_plan(plan_path, move=move, report_dir=report_dir, staging=staging)
    total = len(reports)
    copied = sum(1 for item in reports if item.get("status") == "copied")
    moved = sum(1 for item in reports if item.get("status") == "moved")
    skipped = sum(1 for item in reports if str(item.get("status", "")).startswith("skipped"))
    failed = sum(1 for item in reports if item.get("status") == "failed")
    preflight_failed = sum(1 for item in reports if item.get("status") == "preflight_failed")
    print(f"执行完成：共 {total} 条，复制 {copied}，移动 {moved}，跳过 {skipped}，失败 {failed}，预检失败 {preflight_failed}")
    report_root = Path(report_dir) if report_dir else Path(plan_path).parent
    print(f"执行报告：{(report_root / 'apply_report.jsonl').resolve()}")


def run_undo(report_path: str, report_dir: str | None):
    reports = undo_apply_report(report_path, report_dir=report_dir)
    undone = sum(1 for item in reports if str(item.get("status", "")).startswith("undone"))
    skipped = sum(1 for item in reports if item.get("status") == "skipped")
    failed = sum(1 for item in reports if item.get("status") == "failed")
    print(f"回滚完成：恢复 {undone}，跳过 {skipped}，失败 {failed}")
    report_root = Path(report_dir) if report_dir else Path(report_path).parent
    print(f"回滚报告：{(report_root / 'undo_report.jsonl').resolve()}")


def run_show(db_path: str, limit: int):
    conn = connect_db(db_path)
    init_db(conn)
    rows = list_documents(conn, limit)
    conn.close()

    if not rows:
        print("数据库中暂无文档")
        return

    for row in rows:
        (
            doc_id, file_name, file_ext, file_size, text_length, category,
            subcategory, content_type, tags, suggested_path, recommend_confidence, preview
        ) = row
        print(
            f"{doc_id}. {file_name} | {file_ext} | {file_size} bytes | "
            f"{text_length} 字 | {content_type or '未知类型'} | "
            f"{category or '未分类'} / {subcategory or '待确认'} | "
            f"置信度 {recommend_confidence if recommend_confidence is not None else '未知'}"
        )
        print(f"标签：{format_tags(tags)}")
        print(f"建议路径：{suggested_path or '暂无'}")
        print((preview or "").replace("\n", " "))
        print("-" * 60)


def run_search(
    db_path: str,
    query: str,
    limit: int,
    model_name: str | None,
    filters: dict | None = None,
    use_index: bool | None = None,
    index_dir: str | None = None,
    rerank: bool | None = None,
    group_by_document: bool | None = None,
):
    from policy_engine import expand_policy_path, load_policy

    policy = load_policy()
    kb = policy.get("knowledge_base") or {}
    effective_index_dir = index_dir or kb.get("index_dir") or "data"
    effective_index_dir = str(expand_policy_path(effective_index_dir))
    if use_index is None:
        use_index = bool(kb.get("auto_use_persistent_index", True))

    rows = []
    if use_index:
        from index_manager import search_persistent_index

        rows = search_persistent_index(
            query,
            top_k=limit,
            model_name=model_name,
            filters=filters or {},
            index_dir=effective_index_dir,
            rerank=rerank,
            group_by_document=group_by_document,
        )
    if not rows:
        conn = connect_db(db_path)
        init_db(conn)
        try:
            from semantic_search import semantic_search

            rows = semantic_search(
                conn,
                query,
                top_k=limit,
                model_name=model_name,
                filters=filters or {},
                rerank=rerank,
                group_by_document=group_by_document,
            )
        finally:
            conn.close()

    if not rows:
        print("没有可检索的文档块，请先 scan 导入文档")
        return

    for i, row in enumerate(rows, start=1):
        preview = row.get("highlight") or row["content"][:260].replace("\n", " ")
        print(
            f"{i}. {row['file_name']} | {row.get('category') or '未分类'} | "
            f"{row.get('target_policy') or '无策略'} | 风险 {row.get('risk_level') or 'none'} | "
            f"综合 {row.get('hybrid_score', row['semantic_score']):.4f} | 语义 {row['semantic_score']:.4f} | 关键词 {row.get('keyword_score', 0):.4f}"
        )
        print(f"路径：{row['file_path']}")
        print(f"块：{row['chunk_index']}")
        if row.get("match_reason"):
            print(f"命中原因：{row['match_reason']}")
        print(preview)
        print("-" * 60)


def run_cache(db_path: str, action: str, stage: str | None):
    conn = connect_db(db_path)
    init_db(conn)
    try:
        if action == "status":
            stats = cache_stats(conn)
            print(f"缓存总数：{stats['total']}")
            for key, value in stats["by_status"].items():
                print(f"{key}: {value}")
        elif action == "clear":
            clear_file_cache(conn, stage)
            print(f"缓存已清理：{stage or 'all'}")
    finally:
        conn.close()


def run_jobs(db_path: str, action: str, run_id: str | None):
    conn = connect_db(db_path)
    init_db(conn)
    try:
        if action == "failed":
            rows = list_failed_tasks(conn, run_id)
            if not rows:
                print("没有失败任务")
                return
            for row in rows:
                print(f"{row[0]} | run={row[1]} | {row[3]} | {row[2]} | {row[4]}")
            return
        for row in list_processing_runs(conn):
            print(f"{row[0]} | {row[1]} | {row[5]} | {row[2]} | started={row[6]} | finished={row[7] or ''}")
    finally:
        conn.close()


def run_retry_failed(
    db_path: str,
    run_id: str | None,
    output_dir: str,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    ocr_engine: str,
    video_analysis: str = "keyframes",
    diagnostic_reports: bool = False,
):
    conn = connect_db(db_path)
    init_db(conn)
    tasks = list_failed_tasks(conn, run_id)
    if not tasks:
        conn.close()
        print("没有可重试的失败任务")
        return

    retry_run_id = create_processing_run(conn, "retry-failed", "", output_dir, config={
        "source_run_id": run_id,
        "llm_model": llm_model,
        "vision_model": vision_model,
        "ocr_engine": ocr_engine,
        "no_llm": no_llm,
        "video_analysis": video_analysis,
    })
    stats = RunStats(run_id=retry_run_id, command="retry-failed")
    diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)
    profiles = []
    for task_id, _task_run_id, file_path, stage, _error, _retry_count, _status, _created_at in tasks:
        path = Path(file_path)
        stats.total += 1
        try:
            if not path.exists():
                raise FileNotFoundError("源文件不存在")
            text, chunks, recommendation, profile, cache_hit = classify_path_with_cache(
                conn,
                path,
                llm_model,
                vision_model,
                no_llm,
                ocr_engine,
                incremental=True,
                video_analysis=video_analysis,
            )
            recommendation = make_decision(recommendation, profile)
            save_classification_outputs(conn, output_dir, path, text, chunks, recommendation, profile, diagnostic_dir)
            profiles.append(profile)
            mark_failed_task_retried(conn, task_id, "retried_success")
            stats.mark_success(cache_hit=cache_hit)
            print(f"[重试成功] {path.name}")
        except Exception as exc:
            mark_failed_task_retried(conn, task_id, "failed")
            record_failed_task(conn, retry_run_id, str(path.resolve()), stage, str(exc))
            stats.mark_failed(str(path.resolve()), stage, str(exc))
            print(f"[重试失败] {path.name} | {exc}")
    report_paths = write_profile_reports(str(diagnostic_dir), profiles) if diagnostic_dir else None
    run_paths = write_run_report(str(diagnostic_dir), stats) if diagnostic_dir else None
    finish_processing_run(conn, retry_run_id, "failed" if stats.failed else "success")
    conn.close()
    print(f"重试完成：成功 {stats.success}，失败 {stats.failed}")
    if diagnostic_dir and report_paths and run_paths:
        print(f"诊断报告目录：{diagnostic_dir.resolve()}")
        print(f"画像报告：{report_paths['profile_report'].resolve()}")
        print(f"运行报告：{run_paths['run'].resolve()}")
    else:
        print("诊断报告：未生成（可加 --diagnostic-reports 开启）")


def run_evaluate(
    manifest: str,
    db_path: str,
    output_dir: str,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    ocr_engine: str,
    video_analysis: str,
    incremental: bool,
    diagnostic_reports: bool = False,
):
    conn = connect_db(db_path)
    init_db(conn)
    cases = load_eval_cases(manifest)

    def classify_for_eval(path: Path) -> tuple[dict, dict]:
        text, chunks, recommendation, profile, _cache_hit = classify_path_with_cache(
            conn,
            path,
            llm_model,
            vision_model,
            no_llm,
            ocr_engine,
            incremental,
            video_analysis,
        )
        diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)
        info = save_classification_outputs(conn, output_dir, path, text, chunks, recommendation, profile, diagnostic_dir)
        recommendation = dict(recommendation)
        recommendation["category"] = info.get("category", recommendation.get("category"))
        recommendation["subcategory"] = info.get("subcategory", recommendation.get("subcategory"))
        return recommendation, profile

    try:
        result = evaluate_cases(cases, classify_for_eval)
        diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)
        paths = write_evaluation_outputs(str(diagnostic_dir or output_dir), result)
    finally:
        conn.close()

    print(f"评测完成：样例 {result['total']} 个")
    print(f"一级分类准确率：{result['category_accuracy']:.2%}")
    print(f"二级分类准确率：{result['subcategory_accuracy']:.2%}")
    print(f"风险等级准确率：{result['risk_accuracy']:.2%}")
    if diagnostic_dir:
        print(f"诊断报告目录：{diagnostic_dir.resolve()}")
    print(f"评测报告：{Path(paths['report_md']).resolve()}")


def run_index(db_path: str, action: str, model_name: str | None, index_dir: str | None):
    from index_manager import build_persistent_index, index_status
    from policy_engine import expand_policy_path, load_policy

    kb = (load_policy().get("knowledge_base") or {})
    effective_index_dir = str(expand_policy_path(index_dir or kb.get("index_dir") or "data"))
    effective_model = model_name or kb.get("embedding_model")

    if action == "status":
        status = index_status(effective_index_dir)
        for key, value in status.items():
            print(f"{key}: {value}")
        return

    conn = connect_db(db_path)
    init_db(conn)
    try:
        status = build_persistent_index(conn, model_name=effective_model, index_dir=effective_index_dir)
    finally:
        conn.close()
    print(f"索引状态：{status.get('status')}")
    print(f"向量数量：{status.get('count')}")


def run_review(plan_path: str, output_dir: str | None):
    items, paths = build_review_plan(plan_path, output_dir)
    print(f"复核队列生成完成：{len(items)} 条")
    print(f"JSONL：{paths['jsonl'].resolve()}")
    print(f"CSV：{paths['csv'].resolve()}")
    print(f"摘要：{paths['summary'].resolve()}")


def run_approve(review_plan_path: str, output_dir: str | None):
    jsonl_path, csv_path = approve_review_plan(review_plan_path, output_dir)
    print(f"已生成通过复核后的计划：{jsonl_path.resolve()}")
    print(f"CSV：{csv_path.resolve()}")


def run_edit_decision(db_path: str, plan_path: str, source: str, category: str | None, subcategory: str | None, target_path: str | None, output_path: str | None):
    path, _entries, edited = edit_plan_entry(plan_path, source, category, subcategory, target_path, output_path)
    conn = connect_db(db_path)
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
            "feedback_type": "edit_decision",
            "reason": "用户手动修改整理计划",
        })
    finally:
        conn.close()
    print(f"已修改计划：{path.resolve()}")


def run_feedback(db_path: str, source: str, category: str, subcategory: str, reason: str):
    conn = connect_db(db_path)
    init_db(conn)
    try:
        save_user_feedback(conn, {
            "file_path": source,
            "new_category": category,
            "new_subcategory": subcategory,
            "feedback_type": "manual_feedback",
            "reason": reason,
        })
    finally:
        conn.close()
    print("反馈已保存")


def run_preferences(db_path: str, action: str, path: str | None):
    conn = connect_db(db_path)
    init_db(conn)
    try:
        if action == "export":
            output_path = path or "classification_results/preferences_export.json"
            result = export_preferences(conn, output_path)
            print(f"偏好已导出：{result['path']} | {result['feedback_count']} 条")
        elif action == "import":
            if not path:
                print("preferences import 需要 --path")
                return
            result = import_preferences(conn, path)
            print(f"偏好已导入：{result['imported']} 条，跳过重复：{result['skipped']} 条")
    finally:
        conn.close()


def run_categories(db_path: str, action: str, alias: str | None, category: str | None, subcategory: str | None):
    conn = connect_db(db_path)
    init_db(conn)
    try:
        if action == "alias":
            if not alias or not category:
                print("alias 操作需要 --alias 和 --category")
                return
            save_category_alias(conn, alias, category, subcategory or "")
            print(f"已添加类别别名：{alias} -> {category}/{subcategory or ''}")
            return
        for row in list_category_aliases(conn):
            print(f"{row[0]} -> {row[1]} / {row[2] or ''} | {row[3]}")
    finally:
        conn.close()


def run_audit(db_path: str, output_dir: str, diagnostic_reports: bool = False):
    diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)
    report_dir = str(diagnostic_dir or output_dir)
    conn = connect_db(db_path)
    init_db(conn)
    try:
        paths = write_audit_reports(conn, report_dir)
    finally:
        conn.close()
    if diagnostic_dir:
        print(f"诊断报告目录：{diagnostic_dir.resolve()}")
    print(f"审计报告：{paths['audit'].resolve()}")
    print(f"风险清单：{paths['risk'].resolve()}")
    print(f"复核清单：{paths['review'].resolve()}")


def run_policy(action: str, key: str | None, value: str | None, root: str | None):
    from policy_engine import add_allowed_root, load_policy, save_policy, set_policy_value

    if action == "init":
        path = save_policy(load_policy())
        print(f"策略配置已初始化：{path.resolve()}")
        return
    if action == "add-root":
        if not root:
            print("add-root 需要 --root")
            return
        policy = add_allowed_root(root)
        print("已加入允许根目录：")
        for item in policy.get("allowed_roots", []):
            print(item)
        return
    if action == "set":
        if not key or value is None:
            print("set 需要 --key 和 --value")
            return
        set_policy_value(key, value)
        print(f"策略已更新：{key}")
        return

    print(json.dumps(load_policy(), ensure_ascii=False, indent=2))


def run_vault(action: str, source: str, password: str, output_dir: str | None, delete_original: bool, overwrite: bool):
    from vault import decrypt_file, encrypt_file

    if action == "encrypt":
        result = encrypt_file(source, password, output_dir=output_dir, delete_original=delete_original)
    else:
        result = decrypt_file(source, password, output_dir=output_dir, overwrite=overwrite)
    print(f"{result.status}: {result.message}")
    print(f"源文件：{result.source_path}")
    print(f"输出：{result.output_path}")


def run_doctor(db_path: str):
    diagnostics = collect_diagnostics(db_path)
    for item in diagnostics["checks"]:
        print(f"[{item['status']}] {item['name']}: {item['message']}")


def run_ocr_command(action: str, ocr_engine: str):
    if action == "warmup":
        from ocr_engine import warmup_ocr_engines

        for row in warmup_ocr_engines(ocr_engine):
            print(f"[{row['status']}] {row['engine']}: {row['message']}")


def is_tcp_port_available(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def run_serve(db_path: str, host: str, port: int):
    import uvicorn

    from api_server import create_app

    if not is_tcp_port_available(host, port):
        print(f"端口已被占用：{host}:{port}")
        print(f"如果浏览器已经能打开工作台，可直接访问：http://{host}:{port}")
        print("否则请关闭占用该端口的进程，或换一个端口，例如：")
        print(f"python doc_manager\\main.py serve --host {host} --port {port + 1}")
        return

    app = create_app(db_path=db_path)
    print(f"本地工作台：http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)


def run_watch(
    roots: list[str],
    db_path: str,
    output_dir: str,
    classified_output: str,
    action: str,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    ocr_engine: str,
    min_confidence: float,
    interval: float,
    settle_seconds: float,
    once: bool,
    process_existing: bool,
    video_analysis: str = "keyframes",
    diagnostic_reports: bool = False,
):
    from watcher import watch_roots

    if not roots:
        from policy_engine import load_policy

        roots = list((load_policy().get("watch") or {}).get("roots") or [])
    if not roots:
        print("没有监听目录。请传入 --root，或在 config/policies.json 的 watch.roots 中配置。")
        return
    diagnostic_dir = diagnostic_output_dir(output_dir, diagnostic_reports)
    watch_output_dir = str(diagnostic_dir or output_dir)
    print("开始监听目录：")
    for root in roots:
        print(f"- {root}")
    print(f"动作：{action} | 输出：{output_dir}")

    def process_path(path: Path):
        root = choose_watch_root(path, roots)
        print(f"[监听触发] {path}")
        if action == "scan":
            run_scan(str(root), db_path, output_dir, llm_model, vision_model, no_llm, ocr_engine, incremental=True, video_analysis=video_analysis, diagnostic_reports=diagnostic_reports)
        else:
            run_plan(str(root), db_path, output_dir, classified_output, llm_model, vision_model, no_llm, min_confidence, ocr_engine, incremental=True, video_analysis=video_analysis, diagnostic_reports=diagnostic_reports)

    watch_roots(
        roots,
        watch_output_dir,
        process_path,
        interval=interval,
        settle_seconds=settle_seconds,
        once=once,
        process_existing=process_existing,
    )


def choose_watch_root(path: Path, roots: list[str]) -> Path:
    resolved = path.resolve(strict=False)
    candidates = [Path(root).resolve(strict=False) for root in roots]
    candidates = [root for root in candidates if resolved == root or root in resolved.parents]
    return max(candidates, key=lambda item: len(str(item))) if candidates else path.parent


def run_queue(
    action: str,
    db_path: str,
    job_action: str | None,
    job_id: str | None,
    queue_action: str | None,
    run_at: str | None,
    interval_minutes: float | None,
    priority: int,
    max_attempts: int,
    retry_delay_seconds: float,
    index_dir: str,
    model_name: str,
    output_dir: str,
    ocr_engine: str,
    video_analysis: str,
    llm_model: str,
    vision_model: str,
    no_llm: bool,
    once: bool,
    root: str | None = None,
    classified_output: str | None = None,
    plan_path: str | None = None,
    min_confidence: float = 0.70,
    move: bool = False,
    staging: bool = False,
    report_dir: str | None = None,
    diagnostic_reports: bool = False,
    extract_archives: bool = False,
):
    import time

    from job_queue import (
        acquire_scheduler_lock,
        enqueue_job,
        list_jobs,
        load_history,
        release_scheduler_lock,
        run_due_jobs,
        update_job,
        write_scheduler_heartbeat,
    )
    from policy_engine import load_policy

    if action == "add":
        if not job_action:
            print("queue add 需要 --job-action")
            return
        payload = {
            "root": root,
            "classified_output": classified_output,
            "plan_path": plan_path,
            "report_dir": report_dir,
            "index_dir": index_dir,
            "model_name": model_name,
            "output_dir": output_dir,
            "ocr_engine": ocr_engine,
            "video_analysis": video_analysis,
            "llm_model": llm_model,
            "vision_model": vision_model,
            "no_llm": no_llm,
            "min_confidence": min_confidence,
            "move": move,
            "staging": staging,
            "diagnostic_reports": diagnostic_reports,
            "extract_archives": extract_archives,
        }
        job = enqueue_job(
            job_action,
            payload=payload,
            run_at=run_at,
            interval_minutes=interval_minutes,
            priority=priority,
            max_attempts=max_attempts,
            retry_delay_seconds=retry_delay_seconds,
        )
        print(f"已加入队列：{job['job_id']} | {job['action']} | priority={job['priority']} | run_at={job['run_at']}")
        return

    if action == "list":
        for job in list_jobs():
            print(
                f"{job.get('job_id')} | {job.get('action')} | {job.get('status')} | "
                f"priority={job.get('priority')} | attempts={job.get('attempt_count')}/{job.get('max_attempts')} | "
                f"run_at={job.get('run_at')} | last={job.get('last_status')}"
            )
        return

    if action == "history":
        for item in load_history():
            print(f"{item.get('time')} | {item.get('job_id')} | {item.get('action')} | {item.get('status')} | {item.get('message')}")
        return

    if action == "update":
        if not job_id or not queue_action:
            print("queue update 需要 --job-id 和 --queue-action")
            return
        job = update_job(job_id, queue_action)
        print(f"队列已更新：{job.get('job_id')} | {job.get('status')}")
        return

    def executor(job: dict) -> str:
        payload = job.get("payload") or {}
        job_name = job.get("action")
        job_output_dir = payload.get("output_dir") or output_dir
        job_root = payload.get("root") or root
        job_classified_output = payload.get("classified_output") or classified_output
        job_plan_path = payload.get("plan_path") or plan_path
        job_report_dir = payload.get("report_dir") or report_dir
        job_ocr_engine = payload.get("ocr_engine") or ocr_engine
        job_video_analysis = payload.get("video_analysis") or video_analysis
        job_llm_model = payload.get("llm_model") or llm_model
        job_vision_model = payload.get("vision_model") or vision_model
        job_no_llm = bool(payload.get("no_llm", no_llm))
        job_diagnostic_reports = bool(payload.get("diagnostic_reports", diagnostic_reports))
        job_extract_archives = bool(payload.get("extract_archives", extract_archives))
        if job_name == "index-build":
            run_index(db_path, "build", payload.get("model_name") or model_name, payload.get("index_dir") or index_dir)
            return "索引构建完成"
        if job_name == "retry-failed":
            run_retry_failed(
                db_path,
                None,
                job_output_dir,
                job_llm_model,
                job_vision_model,
                job_no_llm,
                job_ocr_engine,
                job_video_analysis,
                job_diagnostic_reports,
            )
            return "失败任务重试完成"
        if job_name == "scan":
            if not job_root:
                raise ValueError("scan 队列任务需要 --root")
            run_scan(job_root, db_path, job_output_dir, job_llm_model, job_vision_model, job_no_llm, job_ocr_engine, incremental=True, video_analysis=job_video_analysis, diagnostic_reports=job_diagnostic_reports, extract_archives=job_extract_archives)
            return "定时扫描完成"
        if job_name == "plan":
            if not job_root:
                raise ValueError("plan 队列任务需要 --root")
            if not job_classified_output:
                raise ValueError("plan 队列任务需要 --classified-output")
            run_plan(
                job_root,
                db_path,
                job_output_dir,
                job_classified_output,
                job_llm_model,
                job_vision_model,
                job_no_llm,
                float(payload.get("min_confidence") or min_confidence),
                job_ocr_engine,
                incremental=True,
                video_analysis=job_video_analysis,
                diagnostic_reports=job_diagnostic_reports,
                extract_archives=job_extract_archives,
            )
            return "定时整理计划生成完成"
        if job_name == "apply-plan":
            if not job_plan_path:
                raise ValueError("apply-plan 队列任务需要 --plan-path")
            run_apply(job_plan_path, bool(payload.get("move", move)), job_report_dir, bool(payload.get("staging", staging)))
            return "定时应用整理计划完成"
        if job_name == "publish-staging":
            if not job_classified_output:
                raise ValueError("publish-staging 队列任务需要 --classified-output")
            from organizer import publish_staging_area

            report = publish_staging_area(job_classified_output, backup_existing=True, overwrite=False)
            return f"定时发布暂存区完成：发布 {report.get('published_count')} 项，备份 {report.get('backup_count')} 项"
        if job_name == "cache-clear":
            run_cache(db_path, "clear", None)
            return "定时清理分类缓存完成"
        if job_name == "audit-report":
            run_audit(db_path, job_output_dir, True)
            return "定时诊断报告生成完成"
        raise ValueError(f"未知队列动作：{job.get('action')}")

    policy = load_policy()
    sleep_seconds = float((policy.get("automation") or {}).get("scheduler_interval_seconds") or 60)
    if not once:
        stale_seconds = max(sleep_seconds * 3, 300)
        acquire_scheduler_lock(stale_seconds=stale_seconds)
        print(f"调度器锁定成功，心跳间隔：{sleep_seconds} 秒")
    try:
        while True:
            if not once:
                write_scheduler_heartbeat("running")
            results = run_due_jobs(executor, once=True)
            if results:
                for item in results:
                    print(f"[队列执行] {item.get('job_id')} | {item.get('action')} | {item.get('last_status')} | {item.get('last_message')}")
            elif once:
                print("没有到期任务")
            if once:
                return
            time.sleep(sleep_seconds)
    finally:
        if not once:
            release_scheduler_lock()


def format_tags(tags: str | None) -> str:
    if not tags:
        return "暂无"
    try:
        parsed = json.loads(tags)
    except json.JSONDecodeError:
        return tags
    if isinstance(parsed, list):
        return "、".join(str(tag) for tag in parsed)
    return str(parsed)


def main():
    configure_console_encoding()
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/docs.db")

    subparsers = parser.add_subparsers(dest="command")

    scan_parser = subparsers.add_parser("scan")
    scan_parser.add_argument("folder")
    scan_parser.add_argument("--output", default="classification_results")
    scan_parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    scan_parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL)
    scan_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl", "none", "off"])
    scan_parser.add_argument("--video-analysis", default=policy_video_mode(), choices=["off", "metadata", "keyframes", "full"])
    scan_parser.add_argument("--no-llm", action="store_true")
    scan_parser.add_argument("--incremental", action="store_true")
    scan_parser.add_argument("--diagnostic-reports", action="store_true")
    scan_parser.add_argument("--extract-archives", action="store_true", help="扫描前自动解压 zip 压缩包并分类解压后的文件，默认关闭")

    plan_parser = subparsers.add_parser("plan")
    plan_parser.add_argument("folder")
    plan_parser.add_argument("--output", default="classification_results")
    plan_parser.add_argument("--classified-output", required=True)
    plan_parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    plan_parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL)
    plan_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl", "none", "off"])
    plan_parser.add_argument("--video-analysis", default=policy_video_mode(), choices=["off", "metadata", "keyframes", "full"])
    plan_parser.add_argument("--no-llm", action="store_true")
    plan_parser.add_argument("--min-confidence", type=float, default=0.70)
    plan_parser.add_argument("--incremental", action="store_true")
    plan_parser.add_argument("--diagnostic-reports", action="store_true")
    plan_parser.add_argument("--extract-archives", action="store_true", help="生成计划前自动解压 zip 压缩包并分类解压后的文件，默认关闭")

    profile_parser = subparsers.add_parser("profile")
    profile_parser.add_argument("folder")
    profile_parser.add_argument("--output", default="classification_results")
    profile_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl", "none", "off"])
    profile_parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL)
    profile_parser.add_argument("--video-analysis", default=policy_video_mode(), choices=["off", "metadata", "keyframes", "full"])
    profile_parser.add_argument("--no-llm", action="store_true")
    profile_parser.add_argument("--diagnostic-reports", action="store_true")

    apply_parser = subparsers.add_parser("apply")
    apply_parser.add_argument("plan_path")
    apply_parser.add_argument("--move", action="store_true")
    apply_parser.add_argument("--report-dir")
    apply_parser.add_argument("--staging", action="store_true")

    undo_parser = subparsers.add_parser("undo")
    undo_parser.add_argument("apply_report_path")
    undo_parser.add_argument("--report-dir")

    review_parser = subparsers.add_parser("review")
    review_parser.add_argument("plan_path")
    review_parser.add_argument("--output")

    approve_parser = subparsers.add_parser("approve")
    approve_parser.add_argument("review_plan_path")
    approve_parser.add_argument("--output")

    edit_parser = subparsers.add_parser("edit-decision")
    edit_parser.add_argument("plan_path")
    edit_parser.add_argument("--source", required=True)
    edit_parser.add_argument("--category")
    edit_parser.add_argument("--subcategory")
    edit_parser.add_argument("--target-path")
    edit_parser.add_argument("--output")

    feedback_parser = subparsers.add_parser("feedback")
    feedback_parser.add_argument("--source", required=True)
    feedback_parser.add_argument("--category", required=True)
    feedback_parser.add_argument("--subcategory", required=True)
    feedback_parser.add_argument("--reason", default="用户反馈")

    preferences_parser = subparsers.add_parser("preferences")
    preferences_parser.add_argument("action", choices=["export", "import"])
    preferences_parser.add_argument("--path")

    categories_parser = subparsers.add_parser("categories")
    categories_parser.add_argument("action", choices=["list", "alias"])
    categories_parser.add_argument("--alias")
    categories_parser.add_argument("--category")
    categories_parser.add_argument("--subcategory")

    audit_parser = subparsers.add_parser("audit")
    audit_parser.add_argument("--output", default="classification_results")
    audit_parser.add_argument("--diagnostic-reports", action="store_true")

    evaluate_parser = subparsers.add_parser("evaluate")
    evaluate_parser.add_argument("manifest")
    evaluate_parser.add_argument("--output", default="evaluation_results")
    evaluate_parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    evaluate_parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL)
    evaluate_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl", "none", "off"])
    evaluate_parser.add_argument("--video-analysis", default=policy_video_mode(), choices=["off", "metadata", "keyframes", "full"])
    evaluate_parser.add_argument("--no-llm", action="store_true")
    evaluate_parser.add_argument("--incremental", action="store_true")
    evaluate_parser.add_argument("--diagnostic-reports", action="store_true")

    policy_parser = subparsers.add_parser("policy")
    policy_parser.add_argument("action", choices=["show", "init", "set", "add-root"])
    policy_parser.add_argument("--key")
    policy_parser.add_argument("--value")
    policy_parser.add_argument("--root")

    vault_parser = subparsers.add_parser("vault")
    vault_parser.add_argument("action", choices=["encrypt", "decrypt"])
    vault_parser.add_argument("source")
    vault_parser.add_argument("--password", required=True)
    vault_parser.add_argument("--output-dir")
    vault_parser.add_argument("--delete-original", action="store_true")
    vault_parser.add_argument("--overwrite", action="store_true")

    doctor_parser = subparsers.add_parser("doctor")

    ocr_parser = subparsers.add_parser("ocr")
    ocr_parser.add_argument("action", choices=["warmup"])
    ocr_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl"])

    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)

    watch_parser = subparsers.add_parser("watch")
    watch_parser.add_argument("--root", action="append", default=[])
    watch_parser.add_argument("--output", default="classification_results")
    watch_parser.add_argument("--classified-output", default="classified_output")
    watch_parser.add_argument("--action", choices=["scan", "plan"], default="plan")
    watch_parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    watch_parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL)
    watch_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl", "none", "off"])
    watch_parser.add_argument("--video-analysis", default=policy_video_mode(), choices=["off", "metadata", "keyframes", "full"])
    watch_parser.add_argument("--no-llm", action="store_true")
    watch_parser.add_argument("--min-confidence", type=float, default=0.70)
    watch_parser.add_argument("--interval", type=float, default=10.0)
    watch_parser.add_argument("--settle-seconds", type=float, default=8.0)
    watch_parser.add_argument("--once", action="store_true")
    watch_parser.add_argument("--process-existing", action="store_true")
    watch_parser.add_argument("--diagnostic-reports", action="store_true")

    queue_parser = subparsers.add_parser("queue")
    queue_parser.add_argument("action", choices=["add", "list", "run", "history", "update"])
    queue_parser.add_argument("--job-action", choices=["index-build", "retry-failed", "scan", "plan", "apply-plan", "publish-staging", "cache-clear", "audit-report"])
    queue_parser.add_argument("--job-id")
    queue_parser.add_argument("--queue-action", choices=["pause", "resume", "run-now", "delete", "cancel"])
    queue_parser.add_argument("--run-at")
    queue_parser.add_argument("--interval-minutes", type=float)
    queue_parser.add_argument("--priority", type=int, default=50)
    queue_parser.add_argument("--max-attempts", type=int, default=3)
    queue_parser.add_argument("--retry-delay-seconds", type=float, default=300)
    queue_parser.add_argument("--index-dir", default="data")
    queue_parser.add_argument("--model", default="paraphrase-multilingual-MiniLM-L12-v2")
    queue_parser.add_argument("--output", default="classification_results")
    queue_parser.add_argument("--root")
    queue_parser.add_argument("--classified-output")
    queue_parser.add_argument("--plan-path")
    queue_parser.add_argument("--min-confidence", type=float, default=0.70)
    queue_parser.add_argument("--move", action="store_true")
    queue_parser.add_argument("--staging", action="store_true")
    queue_parser.add_argument("--report-dir")
    queue_parser.add_argument("--diagnostic-reports", action="store_true")
    queue_parser.add_argument("--extract-archives", action="store_true")
    queue_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl", "none", "off"])
    queue_parser.add_argument("--video-analysis", default=policy_video_mode(), choices=["off", "metadata", "keyframes", "full"])
    queue_parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    queue_parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL)
    queue_parser.add_argument("--no-llm", action="store_true")
    queue_parser.add_argument("--loop", action="store_true")

    cache_parser = subparsers.add_parser("cache")
    cache_parser.add_argument("action", choices=["status", "clear"])
    cache_parser.add_argument("--stage")

    jobs_parser = subparsers.add_parser("jobs")
    jobs_parser.add_argument("action", choices=["list", "failed"])
    jobs_parser.add_argument("--run-id")

    retry_parser = subparsers.add_parser("retry-failed")
    retry_parser.add_argument("--run-id")
    retry_parser.add_argument("--output", default="classification_results")
    retry_parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    retry_parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL)
    retry_parser.add_argument("--ocr-engine", default="auto", choices=["auto", "paddleocr_vl", "paddleocr-vl", "none", "off"])
    retry_parser.add_argument("--video-analysis", default=policy_video_mode(), choices=["off", "metadata", "keyframes", "full"])
    retry_parser.add_argument("--no-llm", action="store_true")
    retry_parser.add_argument("--diagnostic-reports", action="store_true")

    index_parser = subparsers.add_parser("index")
    index_parser.add_argument("action", choices=["build", "status"])
    index_parser.add_argument("--model")
    index_parser.add_argument("--index-dir")

    show_parser = subparsers.add_parser("show")
    show_parser.add_argument("--limit", type=int, default=20)

    search_parser = subparsers.add_parser("search")
    search_parser.add_argument("query")
    search_parser.add_argument("--limit", type=int, default=10)
    search_parser.add_argument("--model")
    search_parser.add_argument("--risk")
    search_parser.add_argument("--policy")
    search_parser.add_argument("--category")
    search_parser.add_argument("--ext")
    search_parser.add_argument("--ocr-status")
    search_parser.add_argument("--quality", choices=["low"])
    search_parser.add_argument("--source")
    search_parser.add_argument("--review", action="store_true")
    search_parser.add_argument("--use-index", dest="use_index", action="store_true")
    search_parser.add_argument("--no-index", dest="use_index", action="store_false")
    search_parser.set_defaults(use_index=None)
    search_parser.add_argument("--index-dir")
    search_parser.add_argument("--rerank", dest="rerank", action="store_true")
    search_parser.add_argument("--no-rerank", dest="rerank", action="store_false")
    search_parser.set_defaults(rerank=None)
    search_parser.add_argument("--group-by-document", dest="group_by_document", action="store_true")
    search_parser.add_argument("--no-group-by-document", dest="group_by_document", action="store_false")
    search_parser.set_defaults(group_by_document=None)

    args = parser.parse_args()

    if args.command == "scan":
        run_scan(args.folder, args.db, args.output, args.llm_model, args.vision_model, args.no_llm, args.ocr_engine, args.incremental, args.video_analysis, args.diagnostic_reports, args.extract_archives)
    elif args.command == "plan":
        run_plan(
            args.folder,
            args.db,
            args.output,
            args.classified_output,
            args.llm_model,
            args.vision_model,
            args.no_llm,
            args.min_confidence,
            args.ocr_engine,
            args.incremental,
            args.video_analysis,
            args.diagnostic_reports,
            args.extract_archives,
        )
    elif args.command == "profile":
        run_profile(args.folder, args.output, args.ocr_engine, args.vision_model, args.no_llm, args.video_analysis, args.diagnostic_reports)
    elif args.command == "apply":
        run_apply(args.plan_path, args.move, args.report_dir, args.staging)
    elif args.command == "undo":
        run_undo(args.apply_report_path, args.report_dir)
    elif args.command == "review":
        run_review(args.plan_path, args.output)
    elif args.command == "approve":
        run_approve(args.review_plan_path, args.output)
    elif args.command == "edit-decision":
        run_edit_decision(args.db, args.plan_path, args.source, args.category, args.subcategory, args.target_path, args.output)
    elif args.command == "feedback":
        run_feedback(args.db, args.source, args.category, args.subcategory, args.reason)
    elif args.command == "preferences":
        run_preferences(args.db, args.action, args.path)
    elif args.command == "categories":
        run_categories(args.db, args.action, args.alias, args.category, args.subcategory)
    elif args.command == "audit":
        run_audit(args.db, args.output, args.diagnostic_reports)
    elif args.command == "evaluate":
        run_evaluate(
            args.manifest,
            args.db,
            args.output,
            args.llm_model,
            args.vision_model,
            args.no_llm,
            args.ocr_engine,
            args.video_analysis,
            args.incremental,
            args.diagnostic_reports,
        )
    elif args.command == "policy":
        run_policy(args.action, args.key, args.value, args.root)
    elif args.command == "vault":
        run_vault(args.action, args.source, args.password, args.output_dir, args.delete_original, args.overwrite)
    elif args.command == "doctor":
        run_doctor(args.db)
    elif args.command == "ocr":
        run_ocr_command(args.action, args.ocr_engine)
    elif args.command == "serve":
        run_serve(args.db, args.host, args.port)
    elif args.command == "watch":
        run_watch(
            args.root,
            args.db,
            args.output,
            args.classified_output,
            args.action,
            args.llm_model,
            args.vision_model,
            args.no_llm,
            args.ocr_engine,
            args.min_confidence,
            args.interval,
            args.settle_seconds,
            args.once,
            args.process_existing,
            args.video_analysis,
            args.diagnostic_reports,
        )
    elif args.command == "queue":
        run_queue(
            args.action,
            args.db,
            args.job_action,
            args.job_id,
            args.queue_action,
            args.run_at,
            args.interval_minutes,
            args.priority,
            args.max_attempts,
            args.retry_delay_seconds,
            args.index_dir,
            args.model,
            args.output,
            args.ocr_engine,
            args.video_analysis,
            args.llm_model,
            args.vision_model,
            args.no_llm,
            once=not args.loop,
            root=args.root,
            classified_output=args.classified_output,
            plan_path=args.plan_path,
            min_confidence=args.min_confidence,
            move=args.move,
            staging=args.staging,
            report_dir=args.report_dir,
            diagnostic_reports=args.diagnostic_reports,
            extract_archives=args.extract_archives,
        )
    elif args.command == "cache":
        run_cache(args.db, args.action, args.stage)
    elif args.command == "jobs":
        run_jobs(args.db, args.action, args.run_id)
    elif args.command == "retry-failed":
        run_retry_failed(args.db, args.run_id, args.output, args.llm_model, args.vision_model, args.no_llm, args.ocr_engine, args.video_analysis, args.diagnostic_reports)
    elif args.command == "index":
        run_index(args.db, args.action, args.model, args.index_dir)
    elif args.command == "show":
        run_show(args.db, args.limit)
    elif args.command == "search":
        run_search(
            args.db,
            args.query,
            args.limit,
            args.model,
            {
                "risk": args.risk,
                "policy": args.policy,
                "category": args.category,
                "ext": args.ext,
                "ocr_status": args.ocr_status,
                "quality": args.quality,
                "source": args.source,
                "review": True if args.review else None,
            },
            args.use_index,
            args.index_dir,
            args.rerank,
            args.group_by_document,
        )
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
