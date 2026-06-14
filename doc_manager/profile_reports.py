"""画像报告模块，把复杂的文件画像整理成 CSV/JSONL，方便人工检查。"""

import csv
import json
from pathlib import Path


def write_profile_reports(output_dir: str, profiles: list[dict]) -> dict[str, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)

    paths = {
        "profile_report": root / "profile_report.csv",
        "ocr_report": root / "ocr_report.csv",
        "sensitive_report": root / "sensitive_report.csv",
        "duplicate_report": root / "duplicate_report.csv",
        "image_quality_report": root / "image_quality_report.csv",
        "profile_jsonl": root / "file_profiles.jsonl",
    }

    write_jsonl(paths["profile_jsonl"], profiles)
    write_csv(paths["profile_report"], profiles, [
        "file_name", "file_path", "file_ext", "content_hash", "text_length",
        "ocr_engine", "ocr_status", "ocr_confidence", "risk_level",
        "quality_score", "duplicate_key",
    ], profile_row)
    write_csv(paths["ocr_report"], profiles, [
        "file_name", "file_path", "ocr_engine", "ocr_status", "ocr_confidence",
        "ocr_text_length", "ocr_error",
    ], ocr_row)
    write_csv(paths["sensitive_report"], profiles, [
        "file_name", "file_path", "risk_level", "summary", "matches",
    ], sensitive_row)
    write_csv(paths["duplicate_report"], profiles, [
        "file_name", "file_path", "content_hash", "ahash", "dhash", "phash", "fingerprint_status",
    ], duplicate_row)
    write_csv(paths["image_quality_report"], profiles, [
        "file_name", "file_path", "width", "height", "format", "brightness",
        "blur_score", "quality_score", "issues",
    ], quality_row)
    return paths


def write_jsonl(path: Path, profiles: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for profile in profiles:
            f.write(json.dumps(compact_profile(profile), ensure_ascii=False, default=str) + "\n")


def write_csv(path: Path, profiles: list[dict], fieldnames: list[str], row_builder) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for profile in profiles:
            writer.writerow(row_builder(profile))


def compact_profile(profile: dict) -> dict:
    data = dict(profile)
    blocks = data.get("ocr_blocks") or []
    if len(json.dumps(blocks, ensure_ascii=False, default=str)) > 20000:
        data["ocr_blocks"] = blocks[:20]
        data["ocr_blocks_truncated"] = True
    return data


def profile_row(profile: dict) -> dict:
    quality = profile.get("image_quality") or {}
    sensitive = profile.get("sensitive") or {}
    fingerprint = profile.get("image_fingerprint") or {}
    return {
        "file_name": profile.get("file_name", ""),
        "file_path": profile.get("file_path", ""),
        "file_ext": profile.get("file_ext", ""),
        "content_hash": profile.get("content_hash", ""),
        "text_length": len(profile.get("combined_text") or ""),
        "ocr_engine": profile.get("ocr_engine", ""),
        "ocr_status": profile.get("ocr_status", ""),
        "ocr_confidence": profile.get("ocr_confidence", ""),
        "risk_level": sensitive.get("risk_level", ""),
        "quality_score": quality.get("quality_score", ""),
        "duplicate_key": fingerprint.get("dhash") or fingerprint.get("ahash") or profile.get("content_hash", ""),
    }


def ocr_row(profile: dict) -> dict:
    return {
        "file_name": profile.get("file_name", ""),
        "file_path": profile.get("file_path", ""),
        "ocr_engine": profile.get("ocr_engine", ""),
        "ocr_status": profile.get("ocr_status", ""),
        "ocr_confidence": profile.get("ocr_confidence", ""),
        "ocr_text_length": len(profile.get("ocr_text") or ""),
        "ocr_error": profile.get("ocr_error", ""),
    }


def sensitive_row(profile: dict) -> dict:
    sensitive = profile.get("sensitive") or {}
    return {
        "file_name": profile.get("file_name", ""),
        "file_path": profile.get("file_path", ""),
        "risk_level": sensitive.get("risk_level", ""),
        "summary": sensitive.get("summary", ""),
        "matches": json.dumps(sensitive.get("matches") or [], ensure_ascii=False),
    }


def duplicate_row(profile: dict) -> dict:
    fingerprint = profile.get("image_fingerprint") or {}
    return {
        "file_name": profile.get("file_name", ""),
        "file_path": profile.get("file_path", ""),
        "content_hash": profile.get("content_hash", ""),
        "ahash": fingerprint.get("ahash", ""),
        "dhash": fingerprint.get("dhash", ""),
        "phash": fingerprint.get("phash", ""),
        "fingerprint_status": fingerprint.get("status", ""),
    }


def quality_row(profile: dict) -> dict:
    quality = profile.get("image_quality") or {}
    return {
        "file_name": profile.get("file_name", ""),
        "file_path": profile.get("file_path", ""),
        "width": quality.get("width", ""),
        "height": quality.get("height", ""),
        "format": quality.get("format", ""),
        "brightness": quality.get("brightness", ""),
        "blur_score": quality.get("blur_score", ""),
        "quality_score": quality.get("quality_score", ""),
        "issues": "、".join(quality.get("issues") or []),
    }
