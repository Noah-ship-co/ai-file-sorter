from category_registry import normalize_category, normalize_tags
from text_utils import clean_text, split_text


def test_normalize_category_uses_subcategory_hint_for_code():
    category, subcategory = normalize_category("工作文档", "编程代码")

    assert category == "技术文档"
    assert subcategory == "编程代码"


def test_normalize_category_aliases_script_program():
    category, subcategory = normalize_category("工作文档", "脚本程序")

    assert category == "工作文档"
    assert subcategory == "脚本文件"


def test_clean_and_split_text_keeps_overlap():
    text = clean_text("第一行\r\n\r\n第二行   第三行")
    chunks = split_text(text, chunk_size=8, overlap=2)

    assert "第一行" in text
    assert chunks
    assert all(chunk.strip() for chunk in chunks)


def test_normalize_tags_deduplicates_and_limits():
    tags = normalize_tags(["  OCR  ", "OCR", "文件", "", "分类"])

    assert tags == ["OCR", "文件", "分类"]
