"""文件画像构建模块，把文本、OCR、图片、视频和敏感检测结果合成统一画像。"""

import json
from pathlib import Path

from duplicate_detector import image_fingerprint, sha256_file
from extractors import extract_text
from file_types import DOCUMENT_EXTS, IMAGE_EXTS, TEXT_LIKE_EXTS, VIDEO_EXTS
from image_quality import analyze_image_quality
from ocr_engine import OCRResult, run_ocr
from sensitive_detector import detect_sensitive
from text_utils import clean_text
from video_understanding import analyze_video


def build_file_profile(
    path: Path,
    ocr_engine: str = "auto",
    vision_model: str = "qwen2.5vl:3b",
    no_llm: bool = False,
    video_analysis: str = "keyframes",
) -> dict:
    sensitive_review_enabled, sensitive_review_model = sensitive_review_config()
    ext = path.suffix.lower()
    content_hash = sha256_file(path)
    native_text = ""
    ocr = OCRResult("", "", [], 0.0, "none", "skipped")
    quality = {"is_image": False, "quality_score": None, "issues": []}
    fingerprint = {"ahash": "", "dhash": "", "phash": "", "status": "not_image"}
    video_understanding = {"status": "not_video", "mode": "off", "summary": ""}

    # 先拿原生文本，只有 PDF 文本太少或很乱码时才补 OCR，避免每个文档都跑重模型。
    if ext in TEXT_LIKE_EXTS:
        native_text = safe_extract_text(path)
        if needs_ocr_for_document(ext, native_text):
            ocr = run_ocr(path, engine=ocr_engine)

    # 图片本身没有稳定文本，所以这里同时做质量、指纹和 OCR，后面分类/去重都会用到。
    if ext in IMAGE_EXTS:
        quality = analyze_image_quality(path)
        fingerprint = image_fingerprint(path)
        ocr = normalize_image_ocr_result(run_ocr(path, engine=ocr_engine))

    # 视频会先被压成一段摘要文本，这样后面的分类链路就不用单独理解视频格式了。
    if ext in VIDEO_EXTS:
        video_understanding = analyze_video(path, vision_model=vision_model, no_llm=no_llm, mode=video_analysis)

    combined_text = build_combined_text(native_text, ocr, video_understanding.get("summary", ""))
    sensitive = detect_sensitive(
        combined_text,
        path.name,
        context_review=sensitive_review_enabled and not no_llm,
        model=sensitive_review_model,
    )

    return {
        "file_path": str(path.resolve()),
        "file_name": path.name,
        "file_ext": ext,
        "content_hash": content_hash,
        "native_text": native_text,
        "ocr_text": ocr.text,
        "ocr_markdown": ocr.markdown,
        "ocr_blocks": ocr.blocks,
        "ocr_engine": ocr.engine,
        "ocr_status": ocr.status,
        "ocr_error": ocr.error,
        "ocr_confidence": ocr.confidence,
        "image_quality": quality,
        "image_fingerprint": fingerprint,
        "video_understanding": video_understanding,
        "sensitive": sensitive,
        "combined_text": combined_text,
        "profile_text": build_profile_text(path, combined_text, ocr, quality, sensitive, fingerprint, video_understanding),
    }


def safe_extract_text(path: Path) -> str:
    try:
        return clean_text(extract_text(path))
    except Exception:
        return ""


def normalize_image_ocr_result(ocr: OCRResult) -> OCRResult:
    if ocr.status == "failed" and "empty_result" in (ocr.error or ""):
        return OCRResult(
            text=ocr.text,
            markdown=ocr.markdown,
            blocks=ocr.blocks,
            confidence=ocr.confidence,
            engine=ocr.engine,
            status="no_text",
            error="",
        )
    return ocr


def sensitive_review_config() -> tuple[bool, str]:
    try:
        from policy_engine import load_policy

        config = load_policy().get("classification") or {}
        return bool(config.get("sensitive_context_review", True)), str(config.get("sensitive_review_model") or "qwen2.5:7b")
    except Exception:
        return True, "qwen2.5:7b"


def needs_ocr_for_document(ext: str, native_text: str) -> bool:
    if ext != ".pdf":
        return False
    compact = "".join((native_text or "").split())
    return len(compact) < 80 or messy_text_ratio(compact) > 0.35


def messy_text_ratio(text: str) -> float:
    if not text:
        return 1.0
    messy = sum(1 for ch in text if ch == "\ufffd" or ord(ch) < 32)
    return messy / len(text)


def build_combined_text(native_text: str, ocr: OCRResult, video_summary: str = "") -> str:
    parts = [native_text or "", ocr.markdown or "", ocr.text or "", video_summary or ""]
    seen = set()
    unique_parts = []
    for part in parts:
        cleaned = clean_text(part)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            unique_parts.append(cleaned)
    return "\n\n".join(unique_parts)


def build_profile_text(
    path: Path,
    combined_text: str,
    ocr: OCRResult,
    quality: dict,
    sensitive: dict,
    fingerprint: dict,
    video_understanding: dict | None = None,
) -> str:
    lines = [
        f"文件名：{path.name}",
        f"扩展名：{path.suffix.lower()}",
        f"OCR引擎：{ocr.engine}",
        f"OCR状态：{ocr.status}",
        f"OCR置信度：{ocr.confidence}",
        f"敏感风险：{sensitive.get('risk_level')}",
        f"敏感摘要：{sensitive.get('summary')}",
    ]
    if quality.get("is_image"):
        lines.extend([
            f"图片尺寸：{quality.get('width')}x{quality.get('height')}",
            f"图片质量分：{quality.get('quality_score')}",
            f"图片问题：{'、'.join(quality.get('issues') or []) or '无'}",
            f"图片指纹：{fingerprint.get('dhash') or fingerprint.get('ahash')}",
        ])
    if video_understanding and video_understanding.get("status") != "not_video":
        lines.extend([
            f"视频理解模式：{video_understanding.get('mode')}",
            f"视频理解状态：{video_understanding.get('status')}",
        ])
    if combined_text:
        lines.extend(["正文/OCR内容：", combined_text])
    return "\n".join(lines).strip()


def profile_to_json(profile: dict) -> str:
    return json.dumps(profile, ensure_ascii=False, default=str)
