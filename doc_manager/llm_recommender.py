"""本地模型推荐模块，负责把文件文本或图片交给 Ollama 模型生成分类 JSON。"""

import base64
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path


def normalize_ollama_host(value: str | None) -> str:
    host = (value or "http://localhost:11434").strip()
    if not host.startswith(("http://", "https://")):
        host = "http://" + host
    return host.rstrip("/")


DEFAULT_OLLAMA_URL = normalize_ollama_host(os.environ.get("OLLAMA_HOST")) + "/api/chat"
DEFAULT_LLM_MODEL = os.environ.get("AI_SORTER_LLM_MODEL", "qwen2.5:1.5b")
DEFAULT_VISION_MODEL = os.environ.get("AI_SORTER_VISION_MODEL", "qwen2.5vl:3b")


def recommend_document(
    file_name: str,
    text: str,
    model: str = DEFAULT_LLM_MODEL,
    endpoint: str = DEFAULT_OLLAMA_URL,
    timeout: int = 120,
) -> dict:
    prompt = build_document_prompt(file_name, text)
    return complete_recommendation(
        prompt=prompt,
        fallback=fallback_recommendation(file_name, "document"),
        model=model,
        endpoint=endpoint,
        timeout=timeout,
    )


def recommend_image(
    image_path: Path,
    context_text: str = "",
    model: str = DEFAULT_VISION_MODEL,
    endpoint: str = DEFAULT_OLLAMA_URL,
    timeout: int = 180,
) -> dict:
    prompt = build_image_prompt(image_path, context_text=context_text)
    image_payload = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return complete_recommendation(
        prompt=prompt,
        fallback=fallback_recommendation(image_path.name, "image"),
        model=model,
        endpoint=endpoint,
        timeout=timeout,
        images=[image_payload],
    )


def complete_recommendation(
    prompt: str,
    fallback: dict,
    model: str,
    endpoint: str,
    timeout: int,
    images: list[str] | None = None,
) -> dict:
    payload = build_payload(prompt, model, images=images)

    try:
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        # 本地模型偶尔可能没启动，这时宁愿给待确认结果，也不要让整个扫描流程崩掉。
        fallback["reason"] = f"本地模型不可用，保留为未分类：{exc}"
        return fallback

    content = data.get("message", {}).get("content", "")
    try:
        recommendation = parse_json_content(content)
    except ValueError as exc:
        # 模型输出必须能解析成 JSON，否则后面的路径整理会不安全。
        fallback["reason"] = f"本地模型返回格式无效，保留为未分类：{exc}"
        return fallback

    return normalize_recommendation(recommendation, fallback)


def build_payload(prompt: str, model: str, images: list[str] | None = None) -> dict:
    user_message = {
        "role": "user",
        "content": prompt,
    }
    if images:
        user_message["images"] = images

    return {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "你是本地文件整理助手。只输出严格 JSON，不输出 Markdown 或解释性前后缀。",
            },
            user_message,
        ],
        "stream": False,
        "format": {
            "type": "object",
            "properties": {
                "content_type": {"type": "string"},
                "category": {"type": "string"},
                "subcategory": {"type": "string"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 8,
                },
                "suggested_path": {"type": "string"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "reason": {"type": "string"},
            },
            "required": [
                "content_type",
                "category",
                "subcategory",
                "tags",
                "suggested_path",
                "confidence",
                "reason",
            ],
        },
        "options": {
            "temperature": 0.1,
        },
    }


def build_document_prompt(file_name: str, text: str) -> str:
    snippet = (text or "")[:5000]
    return f"""
请根据文件名和正文摘录，为这个文件生成开放式分类结果。

要求：
1. category 使用真实、宽泛且可作为一级文件夹的中文类别，例如：财务票据、学习资料、工作文档、个人证件、合同协议、项目资料、技术文档、论文文献、生活资料、其他。
2. subcategory 使用更具体的二级类别。
3. tags 给出 1 到 8 个中文短标签。
4. suggested_path 形如 /一级类别/二级类别/，不要包含文件名。
5. confidence 是 0 到 1 的小数。
6. reason 用一句中文说明分类依据。
7. 不要把所有文件硬塞进固定类别；无法判断时使用 category=其他，subcategory=待确认。

文件名：{file_name}
正文摘录：
{snippet}
""".strip()


def build_image_prompt(image_path: Path, context_text: str = "") -> str:
    metadata = collect_image_metadata(image_path)
    context = (context_text or "")[:5000]
    return f"""
请观察图片内容并生成文件整理分类结果。

要求：
1. content_type 应体现图片类型，例如：照片、截图、票据图片、证件图片、课件截图、设计素材、聊天截图、表格截图、其他图片。
2. category 使用真实、宽泛且可作为一级文件夹的中文类别。
3. subcategory 使用更具体的二级类别。
4. tags 给出 1 到 8 个中文短标签。
5. suggested_path 形如 /一级类别/二级类别/，不要包含文件名。
6. confidence 是 0 到 1 的小数。
7. reason 用一句中文说明你看到了什么或依据了哪些视觉信息。
8. 如果图片文字、场景或用途无法判断，使用 category=图片资料，subcategory=待确认。

文件名：{image_path.name}
图片元信息：{metadata}
OCR/文件画像文本：
{context}
""".strip()


def collect_image_metadata(image_path: Path) -> str:
    try:
        from PIL import Image
    except ImportError:
        return f"扩展名={image_path.suffix.lower()}"

    try:
        with Image.open(image_path) as img:
            return (
                f"格式={img.format or image_path.suffix.lower()}, "
                f"尺寸={img.width}x{img.height}, "
                f"模式={img.mode}"
            )
    except Exception:
        return f"扩展名={image_path.suffix.lower()}"


def parse_json_content(content: str) -> dict:
    content = (content or "").strip()
    if not content:
        raise ValueError("空响应")

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            raise ValueError("未找到 JSON 对象")
        return json.loads(match.group(0))


def normalize_recommendation(recommendation: dict, fallback: dict) -> dict:
    category = clean_path_part(recommendation.get("category") or fallback["category"])
    subcategory = clean_path_part(recommendation.get("subcategory") or fallback["subcategory"])
    content_type = clean_tag(recommendation.get("content_type") or fallback["content_type"])

    tags = recommendation.get("tags")
    if not isinstance(tags, list):
        tags = fallback["tags"]
    tags = [clean_tag(str(tag)) for tag in tags if clean_tag(str(tag))]
    tags = tags[:8] or fallback["tags"]

    confidence = recommendation.get("confidence", fallback["confidence"])
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = fallback["confidence"]
    confidence = round(max(0.0, min(1.0, confidence)), 2)

    suggested_path = recommendation.get("suggested_path") or build_suggested_path(category, subcategory)
    suggested_path = normalize_suggested_path(suggested_path, category, subcategory)

    return {
        "content_type": content_type,
        "category": category,
        "subcategory": subcategory,
        "tags": tags,
        "suggested_path": suggested_path,
        "confidence": confidence,
        "reason": str(recommendation.get("reason") or fallback["reason"]).strip(),
        "method": "local_llm",
    }


def fallback_recommendation(file_name: str, content_type: str) -> dict:
    if content_type == "image":
        category = "图片资料"
        subcategory = "待确认"
        tags = ["图片", Path(file_name).suffix.lower().lstrip(".") or "未知格式"]
        type_label = "图片"
    else:
        category = "其他"
        subcategory = "待确认"
        tags = ["待确认", Path(file_name).suffix.lower().lstrip(".") or "未知格式"]
        type_label = "文档"

    return {
        "content_type": type_label,
        "category": category,
        "subcategory": subcategory,
        "tags": tags,
        "suggested_path": build_suggested_path(category, subcategory),
        "confidence": 0.0,
        "reason": "本地模型未能给出可靠分类",
        "method": "metadata_fallback",
    }


def build_suggested_path(category: str, subcategory: str) -> str:
    return f"/{clean_path_part(category)}/{clean_path_part(subcategory)}/"


def normalize_suggested_path(path: str, category: str, subcategory: str) -> str:
    parts = []
    for raw_part in str(path).split("/"):
        if not raw_part.strip():
            continue
        cleaned = clean_path_part(raw_part)
        if cleaned:
            parts.append(cleaned)
    if len(parts) < 2:
        return build_suggested_path(category, subcategory)
    return "/" + "/".join(parts[:3]) + "/"


def clean_tag(tag: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(tag)).strip()


def clean_path_part(part: str) -> str:
    cleaned = clean_tag(part)
    return cleaned or "待确认"
