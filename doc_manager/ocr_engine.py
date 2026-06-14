"""OCR 调度模块，默认只使用最强的本地 OCR 引擎，避免自动下载多个模型。"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class OCRResult:
    text: str
    markdown: str
    blocks: list[dict]
    confidence: float
    engine: str
    status: str
    error: str = ""


def run_ocr(path: Path, engine: str = "auto") -> OCRResult:
    if engine in {"none", "off"}:
        return OCRResult("", "", [], 0.0, "none", "skipped")

    candidates = engine_candidates(engine)
    last_error = ""
    for candidate in candidates:
        try:
            result = run_paddle_engine(path, candidate)
        except Exception as exc:
            last_error = f"{candidate}: {exc}"
            continue
        if result.status == "ok" and result.text.strip():
            return result
        last_error = result.error or f"{candidate}: empty_result"

    return OCRResult("", "", [], 0.0, ",".join(candidates), "failed", last_error)


def warmup_ocr_engines(engine: str = "auto") -> list[dict]:
    results = []
    for candidate in engine_candidates(engine):
        try:
            create_paddle_pipeline(candidate)
            results.append({"engine": candidate, "status": "ok", "message": "预热成功"})
        except Exception as exc:
            results.append({"engine": candidate, "status": "failed", "message": str(exc)})
    return results


def engine_candidates(engine: str) -> list[str]:
    if engine == "auto":
        # 默认只使用最强的 PaddleOCR-VL，避免 auto 模式逐个初始化三个引擎，
        # 导致首次运行时自动下载多套模型并占用大量磁盘空间。
        return ["paddleocr_vl"]
    aliases = {"paddleocr-vl": "paddleocr_vl"}
    return [aliases.get(engine, engine)]


def run_paddle_engine(path: Path, engine: str) -> OCRResult:
    pipeline = create_paddle_pipeline(engine)
    raw = pipeline.predict(str(path))
    return normalize_raw_result(raw, engine)


def create_paddle_pipeline(engine: str):
    if engine == "paddleocr_vl":
        from paddleocr import PaddleOCRVL

        return PaddleOCRVL(
            use_doc_orientation_classify=True,
            use_doc_unwarping=True,
            use_layout_detection=True,
            use_ocr_for_image_block=True,
        )

    raise ValueError(f"未知 OCR 引擎：{engine}")


def normalize_raw_result(raw: Any, engine: str) -> OCRResult:
    items = raw if isinstance(raw, list) else [raw]
    blocks = []
    scores = []
    text_parts = []
    markdown_parts = []

    for item in items:
        data = to_plain_data(item)
        if isinstance(data, dict):
            blocks.append(data)
            text_parts.extend(extract_texts(data))
            markdown_parts.extend(extract_markdown(data))
            scores.extend(extract_scores(data))
        elif isinstance(data, str):
            text_parts.append(data)
        else:
            text_parts.append(str(data))

    text = "\n".join(part.strip() for part in text_parts if str(part).strip())
    markdown = "\n\n".join(part.strip() for part in markdown_parts if str(part).strip()) or text
    confidence = round(sum(scores) / len(scores), 3) if scores else (0.75 if text else 0.0)
    status = "ok" if text else "empty"
    return OCRResult(text, markdown, blocks, confidence, engine, status)


def to_plain_data(item: Any) -> Any:
    for attr in ("json", "to_dict"):
        value = getattr(item, attr, None)
        if value is None:
            continue
        data = value() if callable(value) else value
        if isinstance(data, str):
            try:
                return json.loads(data)
            except json.JSONDecodeError:
                return data
        return data
    if isinstance(item, (dict, list, str, int, float, type(None))):
        return item
    return str(item)


def extract_texts(data: Any) -> list[str]:
    texts = []
    if isinstance(data, dict):
        for key, value in data.items():
            key_lower = str(key).lower()
            if key_lower in {"text", "content", "rec_text", "transcription"} and isinstance(value, str):
                texts.append(value)
            elif key_lower in {"rec_texts", "texts"} and isinstance(value, list):
                texts.extend(str(item) for item in value if str(item).strip())
            else:
                texts.extend(extract_texts(value))
    elif isinstance(data, list):
        for item in data:
            texts.extend(extract_texts(item))
    return texts


def extract_markdown(data: Any) -> list[str]:
    markdown = []
    if isinstance(data, dict):
        for key, value in data.items():
            key_lower = str(key).lower()
            if key_lower in {"markdown", "md"} and isinstance(value, str):
                markdown.append(value)
            else:
                markdown.extend(extract_markdown(value))
    elif isinstance(data, list):
        for item in data:
            markdown.extend(extract_markdown(item))
    return markdown


def extract_scores(data: Any) -> list[float]:
    scores = []
    if isinstance(data, dict):
        for key, value in data.items():
            key_lower = str(key).lower()
            if key_lower in {"score", "confidence", "rec_score"}:
                append_score(scores, value)
            elif key_lower in {"scores", "rec_scores"} and isinstance(value, list):
                for item in value:
                    append_score(scores, item)
            else:
                scores.extend(extract_scores(value))
    elif isinstance(data, list):
        for item in data:
            scores.extend(extract_scores(item))
    return scores


def append_score(scores: list[float], value: Any) -> None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return
    if 0 <= number <= 1:
        scores.append(number)
