"""敏感信息规则检测模块，先用可控规则找出身份证、密钥、工资等风险线索。"""

import re


PATTERNS = {
    "身份证号": re.compile(r"(?<!\d)([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?!\d)"),
    "手机号": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "银行卡号": re.compile(r"(?<!\d)(?:\d[ -]?){16,19}(?!\d)"),
    "邮箱": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "可能的密钥": re.compile(r"(?:api[_-]?key|secret|token|password|passwd|access[_-]?key)\s*[:=]\s*['\"]?[^'\"\s]{8,}", re.I),
    "私钥": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "护照号": re.compile(r"(?<![A-Za-z0-9])(?:E|G|P|S)\d{8}(?![A-Za-z0-9])", re.I),
}

KEYWORDS = {
    "合同": ["合同", "协议", "甲方", "乙方", "签署", "违约"],
    "发票": ["发票", "税额", "价税合计", "纳税人识别号", "开票"],
    "病历": ["病历", "诊断", "处方", "住院", "门诊", "检查报告"],
    "简历": ["简历", "求职", "教育经历", "工作经历"],
    "工资": ["工资", "薪资", "个税", "社保", "公积金"],
}


def detect_sensitive(text: str, file_name: str = "", context_review: bool = False, model: str = "qwen2.5:7b") -> dict:
    haystack = "\n".join([file_name or "", text or ""])
    matches = []

    for label, pattern in PATTERNS.items():
        found = pattern.findall(haystack)
        if found:
            matches.append({
                "type": label,
                "count": len(found),
                "samples": [mask_sample(str(item)) for item in found[:3]],
            })

    lower_text = haystack.lower()
    for label, words in KEYWORDS.items():
        count = sum(1 for word in words if word.lower() in lower_text)
        if count >= 2:
            matches.append({"type": label, "count": count, "samples": []})

    risk_level = "none"
    if matches:
        risk_level = "medium"
    critical_types = {"身份证号", "银行卡号", "可能的密钥", "私钥"}
    if any(item["type"] in critical_types for item in matches):
        risk_level = "critical"
    elif any(item["type"] in {"病历", "工资", "护照号"} for item in matches):
        risk_level = "high"

    result = {
        "risk_level": risk_level,
        "matches": matches,
        "summary": build_summary(risk_level, matches),
    }
    if context_review and matches:
        from sensitive_context import review_sensitive_context

        result = review_sensitive_context(text, file_name, result, model=model)
    return result


def build_summary(risk_level: str, matches: list[dict]) -> str:
    if risk_level == "none":
        return "未发现明显敏感信息"
    labels = "、".join(item["type"] for item in matches[:6])
    return f"发现{labels}，风险等级：{risk_level}"


def mask_sample(value: str) -> str:
    value = value.strip()
    if len(value) <= 6:
        return "*" * len(value)
    return value[:3] + "*" * max(3, len(value) - 6) + value[-3:]
