"""评测系统模块，用人工标注样例来证明分类效果，而不是只靠演示截图说服别人。"""

import csv
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class EvalCase:
    path: Path
    expected_category: str
    expected_subcategory: str = ""
    expected_risk: str = ""
    note: str = ""


def load_eval_cases(manifest_path: str) -> list[EvalCase]:
    path = Path(manifest_path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("cases", data if isinstance(data, list) else [])
    else:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))

    cases = []
    base = path.parent
    for row in rows:
        file_value = row.get("path") or row.get("file_path") or row.get("file") or ""
        if not file_value:
            continue
        file_path = Path(file_value)
        if not file_path.is_absolute():
            file_path = (base / file_path).resolve()
        cases.append(EvalCase(
            path=file_path,
            expected_category=str(row.get("expected_category") or row.get("category") or "").strip(),
            expected_subcategory=str(row.get("expected_subcategory") or row.get("subcategory") or "").strip(),
            expected_risk=str(row.get("expected_risk") or row.get("risk_level") or "").strip().lower(),
            note=str(row.get("note") or "").strip(),
        ))
    return cases


def evaluate_cases(
    cases: list[EvalCase],
    classifier: Callable[[Path], tuple[dict, dict]],
) -> dict:
    rows = []
    confusion = Counter()
    by_ext = defaultdict(lambda: Counter(total=0, category_ok=0, subcategory_ok=0, risk_ok=0))

    for case in cases:
        recommendation, profile = classifier(case.path)
        predicted_category = str(recommendation.get("category") or "")
        predicted_subcategory = str(recommendation.get("subcategory") or "")
        predicted_risk = str(recommendation.get("risk_level") or (profile.get("sensitive") or {}).get("risk_level") or "none").lower()
        category_ok = normalize_label(predicted_category) == normalize_label(case.expected_category)
        subcategory_ok = (not case.expected_subcategory) or normalize_label(predicted_subcategory) == normalize_label(case.expected_subcategory)
        risk_ok = (not case.expected_risk) or predicted_risk == case.expected_risk

        ext = case.path.suffix.lower() or "无扩展名"
        by_ext[ext]["total"] += 1
        by_ext[ext]["category_ok"] += int(category_ok)
        by_ext[ext]["subcategory_ok"] += int(subcategory_ok)
        by_ext[ext]["risk_ok"] += int(risk_ok)
        confusion[(case.expected_category or "未标注", predicted_category or "未分类")] += 1

        rows.append({
            "file_path": str(case.path),
            "file_ext": ext,
            "expected_category": case.expected_category,
            "predicted_category": predicted_category,
            "category_ok": category_ok,
            "expected_subcategory": case.expected_subcategory,
            "predicted_subcategory": predicted_subcategory,
            "subcategory_ok": subcategory_ok,
            "expected_risk": case.expected_risk,
            "predicted_risk": predicted_risk,
            "risk_ok": risk_ok,
            "confidence": recommendation.get("confidence", ""),
            "method": recommendation.get("method", ""),
            "reason": recommendation.get("reason", ""),
            "note": case.note,
        })

    total = len(rows)
    return {
        "total": total,
        "category_accuracy": ratio(sum(1 for row in rows if row["category_ok"]), total),
        "subcategory_accuracy": ratio(sum(1 for row in rows if row["subcategory_ok"]), total),
        "risk_accuracy": ratio(sum(1 for row in rows if row["risk_ok"]), total),
        "rows": rows,
        "by_ext": summarize_by_ext(by_ext),
        "confusion": [
            {"expected_category": expected, "predicted_category": predicted, "count": count}
            for (expected, predicted), count in confusion.most_common()
        ],
        "errors": [
            row for row in rows
            if not row["category_ok"] or not row["subcategory_ok"] or not row["risk_ok"]
        ],
    }


def normalize_label(value: str) -> str:
    normalized = "".join(str(value or "").lower().split())
    aliases = {
        "脚本程序": "脚本文件",
        "程序脚本": "脚本文件",
        "代码文件": "编程代码",
    }
    return aliases.get(normalized, normalized)


def ratio(value: int, total: int) -> float:
    return round(value / total, 4) if total else 0.0


def summarize_by_ext(by_ext: dict) -> list[dict]:
    result = []
    for ext, counter in sorted(by_ext.items()):
        total = counter["total"]
        result.append({
            "file_ext": ext,
            "total": total,
            "category_accuracy": ratio(counter["category_ok"], total),
            "subcategory_accuracy": ratio(counter["subcategory_ok"], total),
            "risk_accuracy": ratio(counter["risk_ok"], total),
        })
    return result


def write_evaluation_outputs(output_dir: str, result: dict) -> dict:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": root / "evaluation_result.json",
        "cases_csv": root / "evaluation_cases.csv",
        "by_ext_csv": root / "evaluation_by_ext.csv",
        "confusion_csv": root / "evaluation_confusion.csv",
        "errors_csv": root / "evaluation_errors.csv",
        "report_md": root / "evaluation_report.md",
    }
    paths["json"].write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    write_csv(paths["cases_csv"], result["rows"])
    write_csv(paths["by_ext_csv"], result["by_ext"])
    write_csv(paths["confusion_csv"], result["confusion"])
    write_csv(paths["errors_csv"], result["errors"])
    paths["report_md"].write_text(build_evaluation_report(result), encoding="utf-8")
    return {key: str(value) for key, value in paths.items()}


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def build_evaluation_report(result: dict) -> str:
    lines = [
        "# 分类评测报告",
        "",
        f"- 样例数量：{result['total']}",
        f"- 一级分类准确率：{result['category_accuracy']:.2%}",
        f"- 二级分类准确率：{result['subcategory_accuracy']:.2%}",
        f"- 风险等级准确率：{result['risk_accuracy']:.2%}",
        "",
        "## 按扩展名统计",
        "",
        "| 扩展名 | 数量 | 一级分类准确率 | 二级分类准确率 | 风险准确率 |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in result["by_ext"]:
        lines.append(
            f"| {row['file_ext']} | {row['total']} | {row['category_accuracy']:.2%} | "
            f"{row['subcategory_accuracy']:.2%} | {row['risk_accuracy']:.2%} |"
        )

    lines.extend(["", "## 主要混淆", "", "| 标注类别 | 预测类别 | 数量 |", "|---|---|---:|"])
    for row in result["confusion"][:20]:
        lines.append(f"| {row['expected_category']} | {row['predicted_category']} | {row['count']} |")

    lines.extend(["", "## 错误案例", ""])
    if not result["errors"]:
        lines.append("本次评测没有发现标注不一致的案例。")
    else:
        lines.extend(["| 文件 | 标注 | 预测 | 风险标注/预测 |", "|---|---|---|---|"])
        for row in result["errors"][:50]:
            lines.append(
                f"| {Path(row['file_path']).name} | {row['expected_category']} / {row['expected_subcategory']} | "
                f"{row['predicted_category']} / {row['predicted_subcategory']} | "
                f"{row['expected_risk'] or '-'} / {row['predicted_risk']} |"
            )
    return "\n".join(lines) + "\n"
