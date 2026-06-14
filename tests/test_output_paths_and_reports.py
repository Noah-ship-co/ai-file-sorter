from pathlib import Path

from classifier import write_classification_record
from output_paths import DIAGNOSTIC_DIR_NAME, classification_detail_dir, diagnostic_output_dir


def test_diagnostic_output_dir_is_opt_in(tmp_path):
    assert diagnostic_output_dir(tmp_path / "out", False) is None
    assert not (tmp_path / "out" / DIAGNOSTIC_DIR_NAME).exists()

    path = diagnostic_output_dir(tmp_path / "out", True)

    assert path == tmp_path / "out" / DIAGNOSTIC_DIR_NAME
    assert path.exists()


def test_classification_detail_only_writes_when_enabled(tmp_path):
    record = {
        "file_name": "sample.txt",
        "file_path": str(tmp_path / "sample.txt"),
        "content_type": "文档",
        "category": "技术文档",
        "subcategory": "配置文件",
        "method": "test",
        "confidence": 0.9,
        "tags": "测试",
        "suggested_path": "/技术文档/配置文件/",
        "reason": "测试",
    }

    write_classification_record(str(tmp_path / "out"), record)

    assert (tmp_path / "out" / "classification_results.csv").exists()
    assert not (tmp_path / "out" / "技术文档").exists()

    detail_dir = classification_detail_dir(tmp_path / "out" / DIAGNOSTIC_DIR_NAME)
    write_classification_record(str(tmp_path / "out"), record, detail_dir=detail_dir)

    assert (tmp_path / "out" / DIAGNOSTIC_DIR_NAME / "分类详情" / "技术文档" / "sample.txt").exists()
