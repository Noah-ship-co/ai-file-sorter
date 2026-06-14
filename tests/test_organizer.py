from pathlib import Path

from organizer import (
    apply_sort_plan,
    build_sort_plan_entry,
    load_sort_plan,
    staging_target_for,
    undo_apply_report,
    write_sort_plan,
)


def make_entry(source: Path, classified_output: Path, category="技术文档", subcategory="配置文件"):
    return build_sort_plan_entry(
        source,
        classified_output,
        {
            "content_type": "文本",
            "category": category,
            "subcategory": subcategory,
            "confidence": 0.95,
            "target_policy": "normal",
            "risk_level": "none",
            "method": "local_llm",
            "tags": ["测试"],
            "suggested_path": f"/{category}/{subcategory}/",
            "reason": "测试",
        },
        source_hash="",
        min_confidence=0.7,
        planned_destinations=set(),
    )


def test_sort_plan_apply_and_undo_copy(tmp_path):
    source_dir = tmp_path / "input"
    output_dir = tmp_path / "classified"
    report_dir = tmp_path / "reports"
    source_dir.mkdir()
    source = source_dir / "sample.txt"
    source.write_text("hello", encoding="utf-8")

    entry = make_entry(source, output_dir)
    plan_jsonl, _csv = write_sort_plan(str(report_dir), [entry])
    reports = apply_sort_plan(str(plan_jsonl), report_dir=str(report_dir))

    assert reports[0]["status"] == "copied"
    target = Path(reports[0]["target_path"])
    assert target.exists()
    assert source.exists()

    undo_reports = undo_apply_report(str(report_dir / "apply_report.jsonl"), report_dir=str(report_dir))
    assert undo_reports[0]["status"] == "undone_copy"
    assert not target.exists()


def test_staging_apply_writes_to_staging_area(tmp_path):
    source_dir = tmp_path / "input"
    output_dir = tmp_path / "classified"
    report_dir = tmp_path / "reports"
    source_dir.mkdir()
    source = source_dir / "sample.txt"
    source.write_text("hello", encoding="utf-8")

    entry = make_entry(source, output_dir)
    plan_jsonl, _csv = write_sort_plan(str(report_dir), [entry])
    reports = apply_sort_plan(str(plan_jsonl), report_dir=str(report_dir), staging=True)

    assert reports[0]["status"] == "copied"
    assert "_暂存区" in reports[0]["target_path"]
    assert "final_target_path" in reports[0]


def test_preflight_reports_missing_source(tmp_path):
    output_dir = tmp_path / "classified"
    report_dir = tmp_path / "reports"
    missing = tmp_path / "missing.txt"
    entry = {
        "source_path": str(missing),
        "target_path": str(output_dir / "x.txt"),
        "classified_output": str(output_dir),
        "source_hash": "",
    }
    plan_jsonl, _csv = write_sort_plan(str(report_dir), [entry])

    reports = apply_sort_plan(str(plan_jsonl), report_dir=str(report_dir))

    assert reports[0]["status"] == "preflight_failed"
    assert "源文件不存在" in reports[0]["message"]


def test_staging_target_keeps_relative_path(tmp_path):
    root = tmp_path / "out"
    final = root / "技术文档" / "配置文件" / "a.txt"

    staging = staging_target_for(final, root)

    assert staging == root / "_暂存区" / "技术文档" / "配置文件" / "a.txt"


def test_high_risk_review_policy_goes_to_review_dir(tmp_path):
    output_dir = tmp_path / "classified"
    target = destination_for({
        "category": "技术文档",
        "subcategory": "项目报告",
        "confidence": 0.95,
        "risk_level": "high",
        "target_policy": "review",
    }, output_dir)

    assert "_待确认" in str(target)


def destination_for(recommendation, output_dir):
    from organizer import destination_dir_for_recommendation

    return destination_dir_for_recommendation(output_dir, recommendation, 0.7)
