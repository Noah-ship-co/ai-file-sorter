"""生成审计报告的模块，用来把分类后的风险、复核和策略结果汇总给人看。"""

import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from database import list_document_records


def write_audit_reports(conn, output_dir: str) -> dict[str, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    rows = [record_to_dict(row) for row in list_document_records(conn)]
    paths = {
        "audit": root / "audit_report.md",
        "risk": root / "risk_audit.csv",
        "review": root / "review_required.csv",
        "low_confidence": root / "low_confidence.csv",
    }
    write_audit_markdown(paths["audit"], rows)
    write_filtered_csv(paths["risk"], rows, lambda row: row["risk_level"] not in {"", "none"})
    write_filtered_csv(paths["review"], rows, lambda row: row["review_required"])
    write_filtered_csv(paths["low_confidence"], rows, lambda row: safe_float(row["confidence"], 0.0) < 0.70)
    return paths


def record_to_dict(row) -> dict:
    quality = parse_json(row[19])
    sensitive = parse_json(row[20])
    return {
        "document_id": row[0],
        "file_name": row[1],
        "file_path": row[2],
        "file_ext": row[3],
        "content_hash": row[4],
        "category": row[5] or "",
        "subcategory": row[6] or "",
        "content_type": row[7] or "",
        "confidence": row[8] if row[8] is not None else 0.0,
        "risk_level": row[9] or "none",
        "ocr_status": row[10] or "",
        "ocr_confidence": row[11] if row[11] is not None else 0.0,
        "target_policy": row[12] or "",
        "review_required": bool(row[13]),
        "relation_type": row[14] or "",
        "relation_group_id": row[15] or "",
        "duplicate_policy": row[16] or "",
        "evidence": row[17] or "[]",
        "conflicts": row[18] or "[]",
        "quality_score": quality.get("quality_score", ""),
        "sensitive_summary": sensitive.get("summary", ""),
    }


def write_audit_markdown(path: Path, rows: list[dict]) -> None:
    policies = Counter(row["target_policy"] or "unknown" for row in rows)
    risks = Counter(row["risk_level"] or "none" for row in rows)
    categories = Counter(row["category"] or "未分类" for row in rows)
    review_count = sum(1 for row in rows if row["review_required"])

    lines = [
        "# 文件整理审计报告",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 文件总数：{len(rows)}",
        f"- 需要复核：{review_count}",
        "",
        "## 整理策略",
        "",
    ]
    lines.extend(f"- {key}: {value}" for key, value in policies.most_common())
    lines.extend(["", "## 风险等级", ""])
    lines.extend(f"- {key}: {value}" for key, value in risks.most_common())
    lines.extend(["", "## 主要类别", ""])
    lines.extend(f"- {key}: {value}" for key, value in categories.most_common(20))
    lines.extend(["", "## 高风险文件", ""])
    for row in [item for item in rows if item["risk_level"] in {"high", "critical"}][:50]:
        lines.append(f"- {row['risk_level']} | {row['file_name']} | {row['file_path']}")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_filtered_csv(path: Path, rows: list[dict], predicate) -> None:
    fieldnames = [
        "file_name", "file_path", "file_ext", "category", "subcategory",
        "confidence", "risk_level", "target_policy", "review_required",
        "ocr_status", "ocr_confidence", "quality_score", "relation_type",
        "duplicate_policy", "sensitive_summary",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            if predicate(row):
                writer.writerow({key: row.get(key, "") for key in fieldnames})


def parse_json(value: str | None) -> dict:
    try:
        parsed = json.loads(value or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def safe_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
