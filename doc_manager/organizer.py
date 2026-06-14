"""实际整理文件的模块，负责生成目标路径、复制/移动文件和回滚报告。"""

import csv
import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path


PLAN_JSONL_NAME = "sort_plan.jsonl"
PLAN_CSV_NAME = "sort_plan.csv"
APPLY_REPORT_JSONL_NAME = "apply_report.jsonl"
APPLY_REPORT_CSV_NAME = "apply_report.csv"
STAGING_PUBLISH_REPORT_JSONL_NAME = "staging_publish_report.jsonl"
STAGING_PUBLISH_REPORT_CSV_NAME = "staging_publish_report.csv"
REVIEW_DIR = "_待确认"
SECURITY_DIR = "_安全隔离区"
DUPLICATE_DIR = "_重复文件"
LOW_QUALITY_DIR = "_低质量文件"
RESCAN_DIR = "_需重新扫描"
VERSION_DIR = "_版本归档"
ROLLBACK_CONFLICT_DIR = "_回滚冲突"
STAGING_DIR = "_暂存区"
WINDOWS_MAX_PATH_WARNING = 240


def sanitize_path_part(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value or "")).strip(". ")
    if cleaned in {"", ".", ".."}:
        return "待确认"
    return cleaned


def destination_dir_for_recommendation(
    classified_output: Path,
    recommendation: dict,
    min_confidence: float,
) -> Path:
    confidence = safe_float(recommendation.get("confidence"), 0.0)
    method = str(recommendation.get("method") or "")
    category = sanitize_path_part(recommendation.get("category") or "")
    subcategory = sanitize_path_part(recommendation.get("subcategory") or "")
    risk_level = str(recommendation.get("risk_level") or "none").lower()
    target_policy = str(recommendation.get("target_policy") or "normal").lower()

    # critical 风险直接隔离；high 风险如果决策层标成 review，则先进入待确认区。
    if risk_level == "critical" or (risk_level == "high" and target_policy != "review"):
        return classified_output / SECURITY_DIR / sanitize_path_part(risk_level)
    if target_policy == "security":
        return classified_output / SECURITY_DIR / sanitize_path_part(risk_level)
    if target_policy == "duplicate":
        relation_type = sanitize_path_part(recommendation.get("relation_type") or "重复文件")
        return classified_output / DUPLICATE_DIR / relation_type
    if target_policy == "low_quality":
        return classified_output / LOW_QUALITY_DIR
    if target_policy == "rescan":
        return classified_output / RESCAN_DIR
    if target_policy == "version":
        return classified_output / VERSION_DIR / category
    if target_policy == "review":
        return classified_output / REVIEW_DIR

    # 低置信度不直接归档，先放待确认，方便人工看一眼再决定。
    if confidence < min_confidence or method == "metadata_fallback":
        return classified_output / REVIEW_DIR
    if not category or category == "待确认":
        return classified_output / REVIEW_DIR
    if not subcategory or subcategory == "待确认":
        return classified_output / category
    return classified_output / category / subcategory


def build_sort_plan_entry(
    source_path: Path,
    classified_output: Path,
    recommendation: dict,
    source_hash: str,
    min_confidence: float,
    planned_destinations: set[Path],
    default_action: str = "copy",
) -> dict:
    source_path = source_path.resolve()
    classified_output = classified_output.resolve()
    destination_dir = destination_dir_for_recommendation(classified_output, recommendation, min_confidence)
    destination = ensure_unique_destination(destination_dir / source_path.name, source_hash, planned_destinations)
    # 这里再做一次目录边界检查，防止模型或手工编辑把目标路径带到输出目录外。
    ensure_within_directory(destination, classified_output)
    planned_destinations.add(destination.resolve(strict=False))

    return {
        "planned_at": datetime.now().isoformat(timespec="seconds"),
        "source_path": str(source_path),
        "target_path": str(destination),
        "classified_output": str(classified_output),
        "source_hash": source_hash,
        "content_type": recommendation.get("content_type", ""),
        "category": recommendation.get("category", ""),
        "subcategory": recommendation.get("subcategory", ""),
        "confidence": safe_float(recommendation.get("confidence"), 0.0),
        "decision_id": recommendation.get("decision_id", ""),
        "decision_action": recommendation.get("decision_action", ""),
        "target_policy": recommendation.get("target_policy", "normal"),
        "review_required": bool(recommendation.get("review_required", False)),
        "relation_type": recommendation.get("relation_type", ""),
        "relation_group_id": recommendation.get("relation_group_id", ""),
        "duplicate_policy": recommendation.get("duplicate_policy", ""),
        "risk_level": recommendation.get("risk_level", "none"),
        "ocr_status": recommendation.get("ocr_status", ""),
        "ocr_confidence": recommendation.get("ocr_confidence", ""),
        "method": recommendation.get("method", ""),
        "tags": "、".join(recommendation.get("tags", [])),
        "suggested_path": recommendation.get("suggested_path", ""),
        "reason": recommendation.get("reason", ""),
        "evidence": json.dumps(recommendation.get("evidence", []), ensure_ascii=False),
        "conflicts": json.dumps(recommendation.get("conflicts", []), ensure_ascii=False),
        "action": default_action,
        "status": "planned",
    }


def write_sort_plan(output_dir: str, entries: list[dict]) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    jsonl_path = root / PLAN_JSONL_NAME
    csv_path = root / PLAN_CSV_NAME

    with jsonl_path.open("w", encoding="utf-8") as f:
        for entry in entries:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    fieldnames = [
        "planned_at",
        "source_path",
        "target_path",
        "classified_output",
        "source_hash",
        "content_type",
        "category",
        "subcategory",
        "confidence",
        "decision_id",
        "decision_action",
        "target_policy",
        "review_required",
        "relation_type",
        "relation_group_id",
        "duplicate_policy",
        "risk_level",
        "ocr_status",
        "ocr_confidence",
        "method",
        "tags",
        "suggested_path",
        "reason",
        "evidence",
        "conflicts",
        "action",
        "status",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for entry in entries:
            writer.writerow({key: entry.get(key, "") for key in fieldnames})

    return jsonl_path, csv_path


def load_sort_plan(plan_path: str) -> list[dict]:
    path = Path(plan_path)
    entries = []
    with path.open("r", encoding="utf-8") as f:
        for line_number, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"计划文件第 {line_number} 行不是有效 JSON: {exc}") from exc
    return entries


def apply_sort_plan(plan_path: str, move: bool = False, report_dir: str | None = None, staging: bool = False) -> list[dict]:
    entries = load_sort_plan(plan_path)
    plan_file = Path(plan_path)
    report_root = Path(report_dir) if report_dir else plan_file.parent
    report_root.mkdir(parents=True, exist_ok=True)

    preflight = preflight_apply(entries)
    if preflight["failed"]:
        reports = [{**entry, "status": "preflight_failed", "message": message} for entry, message in preflight["failed"]]
        write_apply_report(report_root, reports)
        return reports

    reports = []
    for entry in entries:
        report = apply_one_entry(entry, move=move, staging=staging)
        reports.append(report)

    write_apply_report(report_root, reports)
    return reports


def undo_apply_report(report_path: str, report_dir: str | None = None) -> list[dict]:
    reports = load_sort_plan(report_path)
    report_file = Path(report_path)
    report_root = Path(report_dir) if report_dir else report_file.parent
    report_root.mkdir(parents=True, exist_ok=True)

    undo_reports = []
    for entry in reversed(reports):
        undo_reports.append(undo_one_entry(entry, report_root))

    jsonl_path = report_root / "undo_report.jsonl"
    csv_path = report_root / "undo_report.csv"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for report in undo_reports:
            f.write(json.dumps(report, ensure_ascii=False) + "\n")

    fieldnames = ["undone_at", "source_path", "target_path", "restore_path", "status", "message"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for report in undo_reports:
            writer.writerow({key: report.get(key, "") for key in fieldnames})
    return undo_reports


def undo_one_entry(entry: dict, report_root: Path) -> dict:
    target = Path(entry.get("target_path", ""))
    source = Path(entry.get("source_path", ""))
    status = str(entry.get("status", ""))
    base_report = {
        **entry,
        "undone_at": datetime.now().isoformat(timespec="seconds"),
        "restore_path": str(source),
    }

    if status not in {"moved", "copied"}:
        return {**base_report, "status": "skipped", "message": f"原操作状态 {status} 不需要回滚"}
    if not target.exists():
        return {**base_report, "status": "failed", "message": "目标文件不存在，无法回滚"}

    if status == "copied":
        try:
            target.unlink()
        except OSError as exc:
            return {**base_report, "status": "failed", "message": f"删除复制文件失败：{exc}"}
        return {**base_report, "status": "undone_copy", "message": "已删除 apply 复制出的文件"}

    restore_path = source
    if restore_path.exists():
        conflict_root = report_root / ROLLBACK_CONFLICT_DIR
        conflict_root.mkdir(parents=True, exist_ok=True)
        restore_path = ensure_unique_destination(conflict_root / source.name, file_hash(target), set())

    restore_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(target), str(restore_path))
    return {**base_report, "restore_path": str(restore_path), "status": "undone_move", "message": "已将移动文件恢复"}


def apply_one_entry(entry: dict, move: bool = False, staging: bool = False) -> dict:
    source = Path(entry.get("source_path", ""))
    target = Path(entry.get("target_path", ""))
    classified_output = entry.get("classified_output")
    expected_hash = str(entry.get("source_hash") or "")
    action = "move" if move else "copy"
    base_report = {
        **entry,
        "applied_at": datetime.now().isoformat(timespec="seconds"),
        "requested_action": action,
        "staging": staging,
    }

    if not source.exists() or not source.is_file():
        return {**base_report, "status": "failed", "message": "源文件不存在"}
    if classified_output:
        try:
            ensure_within_directory(target, Path(classified_output))
        except ValueError as exc:
            return {**base_report, "status": "failed", "message": str(exc)}
    if staging and classified_output:
        final_target = target
        target = staging_target_for(final_target, Path(classified_output))
        base_report["final_target_path"] = str(final_target)
        base_report["target_path"] = str(target)

    actual_hash = file_hash(source)
    if expected_hash and actual_hash != expected_hash:
        return {**base_report, "status": "failed", "message": "源文件 hash 与计划不一致"}

    target = ensure_unique_destination(target, actual_hash, set())
    target.parent.mkdir(parents=True, exist_ok=True)

    if target.exists() and file_hash(target) == actual_hash:
        if move:
            source.unlink()
        return {**base_report, "target_path": str(target), "status": "skipped_same_hash", "message": "目标已存在相同文件"}

    try:
        shutil.copy2(source, target)
    except PermissionError as exc:
        return {**base_report, "target_path": str(target), "status": "failed", "message": f"权限不足或文件被占用：{exc}"}
    except OSError as exc:
        return {**base_report, "target_path": str(target), "status": "failed", "message": f"复制失败，可能是路径过长、磁盘或文件锁问题：{exc}"}
    copied_hash = file_hash(target)
    if copied_hash != actual_hash:
        return {**base_report, "target_path": str(target), "status": "failed", "message": "复制后 hash 校验失败"}

    if move:
        source.unlink()
        return {**base_report, "target_path": str(target), "status": "moved", "message": "移动完成"}
    return {**base_report, "target_path": str(target), "status": "copied", "message": "复制完成"}


def preflight_apply(entries: list[dict]) -> dict:
    failed = []
    by_drive: dict[str, int] = {}
    for entry in entries:
        source = Path(entry.get("source_path", ""))
        target = Path(entry.get("target_path", ""))
        if not source.exists() or not source.is_file():
            failed.append((entry, "源文件不存在，预检终止"))
            continue
        if len(str(target.resolve(strict=False))) >= WINDOWS_MAX_PATH_WARNING:
            failed.append((entry, f"目标路径过长，可能在 Windows 上失败：{target}"))
            continue
        drive = target.drive or str(target.anchor)
        by_drive[drive] = by_drive.get(drive, 0) + source.stat().st_size
    for drive, required in by_drive.items():
        probe = Path(drive + "\\") if drive and drive.endswith(":") else Path(".")
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            continue
        if free < required * 1.1:
            failed.append((entries[0], f"磁盘剩余空间不足：需要约 {required} bytes，剩余 {free} bytes"))
    return {"failed": failed}


def staging_target_for(final_target: Path, classified_output: Path) -> Path:
    final_target = final_target.resolve(strict=False)
    classified_output = classified_output.resolve(strict=False)
    try:
        relative = final_target.relative_to(classified_output)
    except ValueError:
        relative = Path(final_target.name)
    return classified_output / STAGING_DIR / relative


def publish_staging_area(classified_output: str | Path, backup_existing: bool = True, overwrite: bool = False) -> dict:
    classified_root = Path(classified_output).resolve(strict=False)
    staging_root = classified_root / STAGING_DIR
    if not staging_root.exists() or not staging_root.is_dir():
        raise FileNotFoundError(f"暂存区不存在：{staging_root}")
    if not any(staging_root.iterdir()):
        raise ValueError(f"暂存区为空：{staging_root}")
    if backup_existing and overwrite:
        raise ValueError("backup_existing 和 overwrite 不能同时启用")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_root = classified_root / f"_旧分类备份_{timestamp}"
    protected_names = {
        STAGING_DIR,
        PLAN_JSONL_NAME,
        PLAN_CSV_NAME,
        APPLY_REPORT_JSONL_NAME,
        APPLY_REPORT_CSV_NAME,
        STAGING_PUBLISH_REPORT_JSONL_NAME,
        STAGING_PUBLISH_REPORT_CSV_NAME,
    }
    system_prefixes = ("_诊断报告", "_系统输出", "_旧分类备份_", "_回滚冲突")
    moved_to_backup = []
    removed_existing = []
    published = []

    classified_root.mkdir(parents=True, exist_ok=True)
    for item in list(classified_root.iterdir()):
        if item.name in protected_names or item.name.startswith(system_prefixes):
            continue
        if backup_existing:
            backup_root.mkdir(parents=True, exist_ok=True)
            destination = ensure_unique_path(backup_root / item.name)
            shutil.move(str(item), str(destination))
            moved_to_backup.append(str(destination))
        elif overwrite:
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
            removed_existing.append(str(item))

    for item in list(staging_root.iterdir()):
        destination = ensure_unique_path(classified_root / item.name)
        shutil.move(str(item), str(destination))
        published.append(str(destination))
    try:
        staging_root.rmdir()
    except OSError:
        pass

    report = {
        "published_at": datetime.now().isoformat(timespec="seconds"),
        "classified_output": str(classified_root),
        "staging_root": str(staging_root),
        "backup_existing": backup_existing,
        "overwrite": overwrite,
        "backup_root": str(backup_root) if moved_to_backup else "",
        "published_count": len(published),
        "backup_count": len(moved_to_backup),
        "removed_count": len(removed_existing),
        "published": published,
        "backed_up": moved_to_backup,
        "removed": removed_existing,
        "status": "published",
    }
    write_staging_publish_report(classified_root, report)
    return report


def ensure_unique_path(path: Path) -> Path:
    path = path.resolve(strict=False)
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = path.with_name(f"{path.stem}_{stamp}{path.suffix}")
    index = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{stamp}_{index}{path.suffix}")
        index += 1
    return candidate


def write_staging_publish_report(report_root: Path, report: dict) -> tuple[Path, Path]:
    jsonl_path = report_root / STAGING_PUBLISH_REPORT_JSONL_NAME
    csv_path = report_root / STAGING_PUBLISH_REPORT_CSV_NAME
    with jsonl_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(report, ensure_ascii=False) + "\n")
    fieldnames = [
        "published_at", "classified_output", "staging_root", "backup_existing", "overwrite",
        "backup_root", "published_count", "backup_count", "removed_count", "status",
    ]
    write_header = not csv_path.exists()
    with csv_path.open("a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        writer.writerow({key: report.get(key, "") for key in fieldnames})
    return jsonl_path, csv_path


def write_apply_report(report_root: Path, reports: list[dict]) -> tuple[Path, Path]:
    jsonl_path = report_root / APPLY_REPORT_JSONL_NAME
    csv_path = report_root / APPLY_REPORT_CSV_NAME

    with jsonl_path.open("w", encoding="utf-8") as f:
        for report in reports:
            f.write(json.dumps(report, ensure_ascii=False) + "\n")

    fieldnames = [
        "applied_at",
        "source_path",
        "target_path",
        "source_hash",
        "category",
        "subcategory",
        "confidence",
        "requested_action",
        "staging",
        "final_target_path",
        "status",
        "message",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for report in reports:
            writer.writerow({key: report.get(key, "") for key in fieldnames})

    return jsonl_path, csv_path


def ensure_unique_destination(destination: Path, source_hash: str, planned_destinations: set[Path]) -> Path:
    destination = destination.resolve(strict=False)
    if destination not in planned_destinations and not destination.exists():
        return destination
    if destination.exists() and destination.is_file() and file_hash(destination) == source_hash:
        return destination

    stem = destination.stem
    suffix = destination.suffix
    short_hash = source_hash[:8] if source_hash else "copy"
    candidate = destination.with_name(f"{stem}_{short_hash}{suffix}")
    index = 2
    while candidate.resolve(strict=False) in planned_destinations or candidate.exists():
        if candidate.exists() and candidate.is_file() and source_hash and file_hash(candidate) == source_hash:
            return candidate
        candidate = destination.with_name(f"{stem}_{short_hash}_{index}{suffix}")
        index += 1
    return candidate.resolve(strict=False)


def ensure_within_directory(path: Path, root: Path) -> None:
    resolved_path = path.resolve(strict=False)
    resolved_root = root.resolve(strict=False)
    if resolved_path != resolved_root and resolved_root not in resolved_path.parents:
        raise ValueError(f"目标路径越界：{resolved_path}")


def safe_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            data = f.read(1024 * 1024)
            if not data:
                break
            h.update(data)
    return h.hexdigest()
