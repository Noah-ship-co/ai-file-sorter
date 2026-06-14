from pathlib import Path

from PIL import Image

from classifier import reset_classification_records, write_classification_record
from image_quality import analyze_image_quality


def sample_record(name: str) -> dict:
    return {
        "file_name": name,
        "file_path": name,
        "content_type": "文档",
        "category": "其他",
        "subcategory": "待确认",
        "method": "test",
        "confidence": 0.8,
        "tags": "测试",
        "suggested_path": "/其他/待确认/",
        "reason": "测试",
    }


def test_reset_classification_records_removes_previous_outputs(tmp_path):
    write_classification_record(str(tmp_path), sample_record("a.txt"))

    assert (tmp_path / "classification_results.csv").exists()
    assert (tmp_path / "classification_results.jsonl").exists()

    reset_classification_records(str(tmp_path))

    assert not (tmp_path / "classification_results.csv").exists()
    assert not (tmp_path / "classification_results.jsonl").exists()


def test_analyze_image_quality_reads_path_with_spaces_and_chinese(tmp_path):
    image_path = tmp_path / "含 空格" / "图片.png"
    image_path.parent.mkdir()
    Image.new("RGB", (800, 800), color=(120, 120, 120)).save(image_path)

    result = analyze_image_quality(image_path)

    assert result["width"] == 800
    assert result["height"] == 800
    assert result["blur_score"] is not None
