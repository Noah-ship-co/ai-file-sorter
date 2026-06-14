"""图片质量分析模块，用简单指标判断图片是否模糊、过暗或需要重新扫描。"""

from pathlib import Path


def analyze_image_quality(path: Path) -> dict:
    result = {
        "is_image": True,
        "width": 0,
        "height": 0,
        "format": "",
        "mode": "",
        "brightness": None,
        "blur_score": None,
        "quality_score": 0.0,
        "issues": [],
    }

    try:
        from PIL import Image, ImageStat
    except ImportError:
        result["issues"].append("missing_pillow")
        return result

    try:
        with Image.open(path) as img:
            result["width"] = img.width
            result["height"] = img.height
            result["format"] = img.format or path.suffix.lower().lstrip(".")
            result["mode"] = img.mode
            gray = img.convert("L")
            stat = ImageStat.Stat(gray)
            brightness = float(stat.mean[0]) if stat.mean else 0.0
            result["brightness"] = round(brightness, 2)
    except Exception as exc:
        result["issues"].append(f"image_open_failed:{exc}")
        return result

    blur_score = estimate_blur_score(path)
    if blur_score is not None:
        result["blur_score"] = round(blur_score, 2)

    issues = result["issues"]
    if result["width"] < 600 or result["height"] < 600:
        issues.append("low_resolution")
    if result["brightness"] is not None and result["brightness"] < 45:
        issues.append("too_dark")
    if result["brightness"] is not None and result["brightness"] > 220:
        issues.append("too_bright")
    if blur_score is not None and blur_score < 80:
        issues.append("possibly_blurry")

    score = 1.0
    if "low_resolution" in issues:
        score -= 0.25
    if "too_dark" in issues or "too_bright" in issues:
        score -= 0.20
    if "possibly_blurry" in issues:
        score -= 0.25
    result["quality_score"] = round(max(0.0, score), 2)
    return result


def estimate_blur_score(path: Path) -> float | None:
    try:
        import cv2
        import numpy as np
        from PIL import Image
    except ImportError:
        return None

    try:
        with Image.open(path) as img:
            image = np.array(img.convert("L"))
    except Exception:
        return None
    return float(cv2.Laplacian(image, cv2.CV_64F).var())
