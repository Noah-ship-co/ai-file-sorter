"""早期的规则分类器，保留它主要是作为无模型时的轻量兜底参考。"""

import csv
import json
import re
from datetime import datetime

from pathlib import Path


CLASSIFICATION_JSONL_NAME = "classification_results.jsonl"
CLASSIFICATION_CSV_NAME = "classification_results.csv"


def reset_classification_records(output_dir: str) -> None:
    root = Path(output_dir)
    for name in (CLASSIFICATION_JSONL_NAME, CLASSIFICATION_CSV_NAME):
        path = root / name
        if path.exists():
            path.unlink()


def write_classification_record(output_dir: str, record: dict, detail_dir: str | Path | None = None) -> None:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)

    record = dict(record)
    record["classified_at"] = datetime.now().isoformat(timespec="seconds")

    jsonl_path = root / CLASSIFICATION_JSONL_NAME
    with jsonl_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    csv_path = root / CLASSIFICATION_CSV_NAME
    exists = csv_path.exists()
    fieldnames = [
        "classified_at",
        "file_name",
        "file_path",
        "content_type",
        "category",
        "subcategory",
        "method",
        "confidence",
        "tags",
        "suggested_path",
        "reason",
    ]
    with csv_path.open("a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not exists:
            writer.writeheader()
        writer.writerow({key: record.get(key, "") for key in fieldnames})

    if detail_dir is None:
        return

    category = sanitize_filename(record.get("category") or "未分类")
    category_dir = Path(detail_dir) / category
    category_dir.mkdir(exist_ok=True)
    safe_name = sanitize_filename(Path(record["file_name"]).stem)
    detail_path = category_dir / f"{safe_name}.txt"
    detail_path.write_text(
        "\n".join([
            f"文件名：{record['file_name']}",
            f"路径：{record['file_path']}",
            f"内容类型：{record.get('content_type', '')}",
            f"类别：{record.get('category', '')}",
            f"子类别：{record.get('subcategory', '')}",
            f"标签：{record.get('tags', '')}",
            f"建议路径：{record.get('suggested_path', '')}",
            f"方法：{record.get('method', '')}",
            f"置信度：{record.get('confidence', '')}",
            f"原因：{record.get('reason', '')}",
            f"时间：{record['classified_at']}",
            "",
        ]),
        encoding="utf-8",
    )


def sanitize_filename(name: str) -> str:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip(". ")
    return safe or "document"
