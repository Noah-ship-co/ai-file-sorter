import sqlite3
import zipfile
from pathlib import Path

from database import init_db
from extractors import extract_archive_metadata, extract_code, extract_spreadsheet, extract_text
from feedback_learner import apply_feedback, infer_preference


def test_zip_extractor_summarizes_project_files_and_text_samples(tmp_path):
    archive = tmp_path / "project.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("README.md", "这是一个本地模型文件分类项目")
        zf.writestr("src/main.py", "import os\n\ndef run():\n    return 'ok'\n")
        zf.writestr("requirements.txt", "pytest\n")

    text = extract_archive_metadata(archive)

    assert "文件数量：3" in text
    assert "README" in text or "readme" in text.lower()
    assert "本地模型文件分类项目" in text
    assert ".py" in text


def test_non_zip_archive_reports_deep_parsing_boundary(tmp_path):
    archive = tmp_path / "sample.rar"
    archive.write_bytes(b"not a real rar, only metadata test")

    text = extract_archive_metadata(archive)

    assert "压缩包" in text
    assert "7z/rar" in text
    assert "深度解析状态" in text


def test_code_extractor_records_symbols_dependencies_and_preview(tmp_path):
    code = tmp_path / "app.py"
    code.write_text("import json\nfrom pathlib import Path\n\nclass Demo:\n    pass\n\ndef run():\n    return Path('.')\n", encoding="utf-8")

    text = extract_code(code)

    assert "代码文件：app.py" in text
    assert "Demo" in text
    assert "run" in text
    assert "json" in text
    assert "pathlib" in text


def test_csv_extractor_reads_table_content(tmp_path):
    table = tmp_path / "finance.csv"
    table.write_text("项目,金额\n收入,100\n支出,60\n", encoding="utf-8")

    text = extract_spreadsheet(table)

    assert "项目 | 金额" in text
    assert "收入 | 100" in text


def test_extract_text_routes_common_formats(tmp_path):
    script = tmp_path / "task.ps1"
    script.write_text("function Invoke-Demo { Write-Output 'ok' }", encoding="utf-8")

    text = extract_text(script)

    assert "代码文件：task.ps1" in text
    assert "Invoke-Demo" in text or "内容摘录" in text


def test_feedback_exact_hash_overrides_recommendation(tmp_path):
    conn = sqlite3.connect(":memory:")
    init_db(conn)
    sample = tmp_path / "合同-模板.txt"
    sample.write_text("合同文本", encoding="utf-8")
    conn.execute(
        """
        INSERT INTO user_feedback
        (file_path, content_hash, old_category, old_subcategory, new_category, new_subcategory, new_target_path, feedback_type, reason)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (str(sample.resolve()), "hash-1", "其他", "待确认", "合同协议", "模板合同", "", "manual", "我手动改过一次"),
    )
    conn.commit()

    updated = apply_feedback(
        conn,
        {"category": "其他", "subcategory": "待确认", "confidence": 0.2, "method": "test", "reason": "原始判断"},
        {"content_hash": "hash-1"},
        sample,
    )

    assert updated["category"] == "合同协议"
    assert updated["subcategory"] == "模板合同"
    assert updated["confidence"] >= 0.88
    assert "feedback" in updated["method"]
    assert "我手动改过一次" in updated["feedback_explanation"]


def test_feedback_infers_preference_from_extension_and_directory_context(tmp_path):
    conn = sqlite3.connect(":memory:")
    init_db(conn)
    old_path = tmp_path / "课程资料" / "python基础.txt"
    new_path = tmp_path / "课程资料" / "python进阶.txt"
    old_path.parent.mkdir()
    old_path.write_text("old", encoding="utf-8")
    new_path.write_text("new", encoding="utf-8")
    conn.execute(
        """
        INSERT INTO user_feedback
        (file_path, content_hash, old_category, old_subcategory, new_category, new_subcategory, new_target_path, feedback_type, reason)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (str(old_path), "", "其他", "待确认", "学习资料", "编程课程", "", "manual", "课程目录里的 python 文件"),
    )
    conn.commit()

    feedback = infer_preference(conn, new_path)

    assert feedback is not None
    assert feedback["new_category"] == "学习资料"
    assert feedback["new_subcategory"] == "编程课程"
