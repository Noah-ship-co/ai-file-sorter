"""人工复核模块，把低置信度、高风险或有冲突的文件挑出来让人确认。"""

import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from organizer import load_sort_plan, write_sort_plan


REVIEW_JSONL = "review_plan.jsonl"
REVIEW_CSV = "review_plan.csv"
REVIEW_SUMMARY = "review_summary.md"


def build_review_plan(plan_path: str, output_dir: str | None = None) -> tuple[list[dict], dict[str, Path]]:
    entries = load_sort_plan(plan_path)
    review_items = [decorate_review_item(entry) for entry in entries if needs_review(entry)]
    review_items.sort(key=lambda item: item["review_priority"], reverse=True)

    root = Path(output_dir) if output_dir else Path(plan_path).parent
    root.mkdir(parents=True, exist_ok=True)
    paths = {
        "jsonl": root / REVIEW_JSONL,
        "csv": root / REVIEW_CSV,
        "summary": root / REVIEW_SUMMARY,
    }
    write_review_jsonl(paths["jsonl"], review_items)
    write_review_csv(paths["csv"], review_items)
    write_review_summary(paths["summary"], entries, review_items)
    return review_items, paths


def needs_review(entry: dict) -> bool:
    risk_level = str(entry.get("risk_level") or "none").lower()
    target_policy = str(entry.get("target_policy") or "")
    confidence = safe_float(entry.get("confidence"), 0.0)
    conflicts = parse_json_list(entry.get("conflicts"))
    review_required = str(entry.get("review_required")).lower() in {"true", "1", "yes"}
    return (
        review_required
        or risk_level in {"high", "critical"}
        or target_policy in {"review", "low_quality", "rescan", "security", "version"}
        or confidence < 0.70
        or bool(conflicts)
    )


def decorate_review_item(entry: dict) -> dict:
    item = dict(entry)
    item["review_priority"] = review_priority(entry)
    item["review_status"] = "pending"
    item["review_note"] = ""
    item["suggested_action"] = suggested_action(entry)
    return item


def review_priority(entry: dict) -> int:
    score = 0
    risk_level = str(entry.get("risk_level") or "none").lower()
    target_policy = str(entry.get("target_policy") or "")
    if risk_level == "critical":
        score += 100
    elif risk_level == "high":
        score += 80
    if target_policy == "security":
        score += 40
    if target_policy in {"rescan", "low_quality"}:
        score += 35
    if target_policy == "review":
        score += 30
    if target_policy == "version":
        score += 20
    if parse_json_list(entry.get("conflicts")):
        score += 25
    if safe_float(entry.get("confidence"), 0.0) < 0.70:
        score += 15
    return score


def suggested_action(entry: dict) -> str:
    target_policy = str(entry.get("target_policy") or "")
    risk_level = str(entry.get("risk_level") or "none").lower()
    if risk_level in {"high", "critical"}:
        return "确认是否隔离或改为普通归档"
    if target_policy == "low_quality":
        return "确认是否重新扫描或保留低质量文件"
    if target_policy == "rescan":
        return "重新 OCR 或重新扫描"
    if target_policy == "version":
        return "确认版本序列是否归档到一起"
    if target_policy == "review":
        return "确认分类或手动修改目标目录"
    return "确认"


def write_review_jsonl(path: Path, items: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def write_review_csv(path: Path, items: list[dict]) -> None:
    fieldnames = [
        "review_priority", "review_status", "suggested_action", "source_path",
        "target_path", "category", "subcategory", "confidence", "risk_level",
        "target_policy", "relation_type", "reason", "conflicts", "review_note",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in items:
            writer.writerow({key: item.get(key, "") for key in fieldnames})


def write_review_summary(path: Path, entries: list[dict], items: list[dict]) -> None:
    policies = Counter(str(entry.get("target_policy") or "normal") for entry in entries)
    risks = Counter(str(entry.get("risk_level") or "none") for entry in entries)
    lines = [
        "# 复核摘要",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 计划总数：{len(entries)}",
        f"- 需要复核：{len(items)}",
        "",
        "## 策略统计",
        "",
    ]
    lines.extend(f"- {key}: {value}" for key, value in policies.most_common())
    lines.extend(["", "## 风险统计", ""])
    lines.extend(f"- {key}: {value}" for key, value in risks.most_common())
    lines.extend(["", "## 高优先级复核", ""])
    for item in items[:20]:
        lines.append(f"- [{item['review_priority']}] {item.get('file_name') or Path(item.get('source_path', '')).name} -> {item.get('target_policy')} / {item.get('risk_level')}")
    path.write_text("\n".join(lines), encoding="utf-8")


def approve_review_plan(review_plan_path: str, output_dir: str | None = None) -> tuple[Path, Path]:
    entries = load_sort_plan(review_plan_path)
    approved = []
    for entry in entries:
        item = dict(entry)
        item["review_status"] = "approved"
        item["status"] = "planned"
        approved.append(item)
    return write_sort_plan(output_dir or str(Path(review_plan_path).parent), approved)


def edit_plan_entry(
    plan_path: str,
    source_match: str,
    category: str | None = None,
    subcategory: str | None = None,
    target_path: str | None = None,
    output_path: str | None = None,
) -> tuple[Path, list[dict], dict]:
    entries = load_sort_plan(plan_path)
    edited = None
    for entry in entries:
        if source_match.lower() in str(entry.get("source_path", "")).lower():
            edited = dict(entry)
            if category:
                entry["category"] = category
            if subcategory:
                entry["subcategory"] = subcategory
            if target_path:
                entry["target_path"] = target_path
            entry["review_required"] = False
            entry["target_policy"] = "normal" if entry.get("target_policy") == "review" else entry.get("target_policy", "normal")
            entry["conflicts"] = "[]"
            entry["evidence"] = append_json_list(entry.get("evidence"), "用户手动修正整理决策")
            edited["new_category"] = entry.get("category", "")
            edited["new_subcategory"] = entry.get("subcategory", "")
            edited["new_target_path"] = entry.get("target_path", "")
            break

    if edited is None:
        raise ValueError(f"未找到匹配源文件：{source_match}")

    path = Path(output_path) if output_path else Path(plan_path)
    with path.open("w", encoding="utf-8") as f:
        for entry in entries:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path, entries, edited


def parse_json_list(value) -> list:
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []


def append_json_list(value, item: str) -> str:
    data = parse_json_list(value)
    data.append(item)
    return json.dumps(data, ensure_ascii=False)


def safe_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
