"""类别规范化模块，用来把模型生成的相近类别收拢到更稳定的目录名。"""

import re


CATEGORY_ALIASES = {
    "发票": "财务票据",
    "票据": "财务票据",
    "票据资料": "财务票据",
    "报销凭证": "财务票据",
    "电子发票": "财务票据",
    "课程资料": "学习资料",
    "学习材料": "学习资料",
    "课件": "学习资料",
    "论文": "论文文献",
    "文献": "论文文献",
    "合同": "合同协议",
    "协议": "合同协议",
    "证件": "个人证件",
    "身份证": "个人证件",
    "图片": "图片资料",
    "照片": "图片资料",
}

SUBCATEGORY_ALIASES = {
    "待分类": "待确认",
    "未知": "待确认",
    "未确定": "待确认",
    "身份证": "身份证件",
    "身份证照": "身份证件",
    "电子发票": "发票",
    "增值税发票": "发票",
    "聊天记录": "聊天截图",
    "脚本程序": "脚本文件",
}

SUBCATEGORY_CATEGORY_HINTS = {
    "编程代码": "技术文档",
    "代码文件": "技术文档",
    "配置文件": "技术文档",
    "脚本文件": "工作文档",
    "开源许可协议": "技术文档",
}


def normalize_category(category: str, subcategory: str) -> tuple[str, str]:
    category = clean_part(category) or "其他"
    subcategory = clean_part(subcategory) or "待确认"

    for key, value in CATEGORY_ALIASES.items():
        if key in category:
            category = value
            break
    for key, value in SUBCATEGORY_ALIASES.items():
        if key in subcategory:
            subcategory = value
            break
    for key, value in SUBCATEGORY_CATEGORY_HINTS.items():
        if key in subcategory:
            category = value
            break

    if category == subcategory and category not in {"其他", "图片资料"}:
        subcategory = "待确认"
    return category, subcategory


def normalize_category_with_db(conn, category: str, subcategory: str) -> tuple[str, str]:
    category, subcategory = normalize_category(category, subcategory)
    cursor = conn.cursor()
    cursor.execute("""
    SELECT canonical_category, canonical_subcategory
    FROM category_aliases
    WHERE alias = ?
    """, (category,))
    row = cursor.fetchone()
    if row:
        category = clean_part(row[0]) or category
        if row[1]:
            subcategory = clean_part(row[1])
    return normalize_category(category, subcategory)


def normalize_tags(tags: list[str]) -> list[str]:
    cleaned = []
    seen = set()
    for tag in tags or []:
        value = clean_part(str(tag))
        if not value or value in seen:
            continue
        seen.add(value)
        cleaned.append(value)
    return cleaned[:8] or ["待确认"]


def clean_part(value: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(value or "")).strip()
