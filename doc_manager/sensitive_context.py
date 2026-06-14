"""敏感信息上下文复核模块，用本地文本模型判断规则命中到底是不是实际风险。"""

import json
import urllib.error
import urllib.request

from llm_recommender import DEFAULT_LLM_MODEL, DEFAULT_OLLAMA_URL, parse_json_content


RISK_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


def review_sensitive_context(
    text: str,
    file_name: str,
    rule_result: dict,
    model: str = DEFAULT_LLM_MODEL,
    endpoint: str = DEFAULT_OLLAMA_URL,
    timeout: int = 90,
) -> dict:
    if not rule_result.get("matches"):
        return rule_result

    # 先由规则找候选，再让本地模型看上下文，主要是为了减少“测试数据/代码示例”的误报。
    prompt = build_sensitive_prompt(text, file_name, rule_result)
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "你是本地隐私与安全风险审查助手。只输出严格 JSON，不输出 Markdown。",
            },
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "format": {
            "type": "object",
            "properties": {
                "risk_level": {"type": "string"},
                "context_type": {"type": "string"},
                "is_likely_real_sensitive": {"type": "boolean"},
                "reason": {"type": "string"},
                "recommended_action": {"type": "string"},
            },
            "required": ["risk_level", "context_type", "is_likely_real_sensitive", "reason", "recommended_action"],
        },
        "options": {"temperature": 0.0},
    }
    try:
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        review = normalize_review(parse_json_content(data.get("message", {}).get("content", "")))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        updated = dict(rule_result)
        updated["context_review"] = {
            "status": "unavailable",
            "reason": f"本地模型上下文复核不可用：{exc}",
        }
        return updated

    updated = dict(rule_result)
    updated["context_review"] = {"status": "ok", **review}
    # 合并风险时仍然保留规则兜底，避免模型一句话就把真实风险完全抹掉。
    updated["risk_level"] = merge_risk(rule_result.get("risk_level", "none"), review["risk_level"], review["is_likely_real_sensitive"])
    updated["summary"] = build_context_summary(updated)
    return updated


def build_sensitive_prompt(text: str, file_name: str, rule_result: dict) -> str:
    snippet = redact_sensitive_text((text or "")[:6000])
    matches = json.dumps(redact_matches(rule_result.get("matches") or []), ensure_ascii=False)
    return f"""
请根据文件名、正文上下文和规则命中情况，判断这个文件是否真的包含敏感信息。

判断要求：
1. 区分真实敏感信息、示例数据、代码变量名、公开模板、测试文本、误报。
2. 不要输出原始敏感内容。
3. risk_level 只能是 none、low、medium、high、critical。
4. context_type 示例：真实个人隐私、财务票据、医疗信息、密钥凭据、合同资料、代码示例、测试数据、公开模板、误报。
5. recommended_action 示例：正常归档、人工复核、隔离保存、加密保存。

文件名：{file_name}
规则初判风险：{rule_result.get("risk_level")}
规则命中：{matches}

正文摘录：
{snippet}
""".strip()


def normalize_review(review: dict) -> dict:
    risk = str(review.get("risk_level") or "medium").lower()
    if risk not in RISK_ORDER:
        risk = "medium"
    return {
        "risk_level": risk,
        "context_type": str(review.get("context_type") or "未知上下文").strip(),
        "is_likely_real_sensitive": bool(review.get("is_likely_real_sensitive", True)),
        "reason": str(review.get("reason") or "").strip(),
        "recommended_action": str(review.get("recommended_action") or "人工复核").strip(),
    }


def merge_risk(rule_risk: str, model_risk: str, likely_real: bool) -> str:
    rule_score = RISK_ORDER.get(rule_risk, 0)
    model_score = RISK_ORDER.get(model_risk, 0)
    if rule_score >= RISK_ORDER["high"]:
        return rule_risk
    if likely_real:
        return max(rule_risk, model_risk, key=lambda item: RISK_ORDER.get(item, 0))
    reduced = max(0, min(rule_score, model_score))
    for label, score in RISK_ORDER.items():
        if score == reduced:
            return label
    return "low"


def redact_sensitive_text(text: str) -> str:
    import re

    patterns = [
        (r"(?<!\d)([1-9]\d{5}(?:19|20)\d{2}\d{7}[\dXx])(?!\d)", "[身份证号已脱敏]"),
        (r"(?<!\d)(1[3-9]\d{9})(?!\d)", "[手机号已脱敏]"),
        (r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)", "[长数字账号已脱敏]"),
        (r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+", r"\1=[凭据已脱敏]"),
    ]
    redacted = text
    for pattern, repl in patterns:
        redacted = re.sub(pattern, repl, redacted)
    return redacted


def redact_matches(matches: list[dict]) -> list[dict]:
    redacted = []
    for match in matches:
        item = dict(match)
        if "value" in item:
            item["value"] = "[已脱敏]"
        if "text" in item:
            item["text"] = "[已脱敏]"
        redacted.append(item)
    return redacted


def build_context_summary(result: dict) -> str:
    base = result.get("summary") or ""
    review = result.get("context_review") or {}
    if review.get("status") != "ok":
        return base
    return (
        f"{base}；上下文判断：{review.get('context_type')}，"
        f"风险={result.get('risk_level')}，建议={review.get('recommended_action')}，"
        f"原因={review.get('reason')}"
    ).strip("；")
