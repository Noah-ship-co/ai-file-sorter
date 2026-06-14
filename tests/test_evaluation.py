import csv
from pathlib import Path

from evaluation import evaluate_cases, load_eval_cases, write_evaluation_outputs


def test_load_eval_cases_supports_relative_csv_paths(tmp_path):
    sample = tmp_path / "a.txt"
    sample.write_text("hello", encoding="utf-8")
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "path,expected_category,expected_subcategory,expected_risk\n"
        "a.txt,技术文档,配置文件,none\n",
        encoding="utf-8",
    )

    cases = load_eval_cases(str(manifest))

    assert cases[0].path == sample.resolve()
    assert cases[0].expected_category == "技术文档"


def test_evaluate_cases_counts_alias_subcategory_as_ok(tmp_path):
    sample = tmp_path / "script.ps1"
    sample.write_text("echo ok", encoding="utf-8")
    cases = load_eval_cases_from_rows(sample, "工作文档", "脚本文件", "none")

    result = evaluate_cases(cases, lambda path: ({
        "category": "工作文档",
        "subcategory": "脚本程序",
        "risk_level": "none",
        "confidence": 0.9,
        "method": "test",
        "reason": "test",
    }, {}))

    assert result["total"] == 1
    assert result["subcategory_accuracy"] == 1.0
    assert not result["errors"]


def test_write_evaluation_outputs_creates_report_files(tmp_path):
    sample = tmp_path / "a.txt"
    sample.write_text("hello", encoding="utf-8")
    cases = load_eval_cases_from_rows(sample, "技术文档", "配置文件", "none")
    result = evaluate_cases(cases, lambda path: ({
        "category": "技术文档",
        "subcategory": "配置文件",
        "risk_level": "none",
        "confidence": 0.9,
        "method": "test",
        "reason": "test",
    }, {}))

    paths = write_evaluation_outputs(str(tmp_path / "out"), result)

    assert Path(paths["report_md"]).exists()
    assert Path(paths["confusion_csv"]).exists()


def load_eval_cases_from_rows(path, category, subcategory, risk):
    from evaluation import EvalCase

    return [EvalCase(path=path, expected_category=category, expected_subcategory=subcategory, expected_risk=risk)]
