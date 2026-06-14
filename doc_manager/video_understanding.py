"""视频理解模块，抽关键帧、调用本地视觉模型，并可选做音频转写。"""

import json
import os
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from llm_recommender import DEFAULT_VISION_MODEL, recommend_image
from media_tools import find_media_tool


DEFAULT_FRAME_COUNT = 4
DEFAULT_FRAME_INTERVAL_SECONDS = 30
DEFAULT_FRAME_POSITIONS = [0.08, 0.35, 0.65, 0.92]
DEFAULT_AUDIO_MAX_SECONDS = 600


def analyze_video(
    path: Path,
    vision_model: str = DEFAULT_VISION_MODEL,
    no_llm: bool = False,
    mode: str = "keyframes",
) -> dict:
    apply_video_policy_env()
    mode = normalize_mode(mode)
    if mode == "off":
        return {"status": "skipped", "mode": mode, "summary": ""}

    result = {
        "status": "ok",
        "mode": mode,
        "frames": [],
        "transcript": "",
        "errors": [],
        "summary": "",
    }
    if mode in {"keyframes", "full"}:
        result["frames"] = analyze_keyframes(path, vision_model, no_llm)
        result["aggregate"] = aggregate_frame_evidence(result["frames"])
    if mode == "full":
        # full 模式会明显更慢，所以只在用户明确选择时才做音频转写。
        transcript = transcribe_audio(path)
        result["transcript"] = transcript.get("text", "")
        if transcript.get("error"):
            result["errors"].append(transcript["error"])

    result["summary"] = build_video_summary(result)
    if result["errors"] and not result["frames"] and not result["transcript"]:
        result["status"] = "partial"
    return result


def normalize_mode(mode: str) -> str:
    value = (mode or "keyframes").lower().strip()
    if value in {"off", "none", "metadata"}:
        return "off"
    if value in {"full", "audio", "transcribe"}:
        return "full"
    return "keyframes"


def analyze_keyframes(path: Path, vision_model: str, no_llm: bool) -> list[dict]:
    ffmpeg = find_media_tool("ffmpeg")
    ffprobe = find_media_tool("ffprobe")
    if not ffmpeg:
        return [{"status": "skipped", "error": "未找到 ffmpeg，跳过关键帧抽取"}]
    if no_llm:
        return [{"status": "skipped", "error": "已启用 no_llm，跳过关键帧视觉识别"}]
    frame_count = int(os.environ.get("AI_SORTER_VIDEO_FRAMES", DEFAULT_FRAME_COUNT))
    interval = int(os.environ.get("AI_SORTER_VIDEO_FRAME_INTERVAL", DEFAULT_FRAME_INTERVAL_SECONDS))
    frame_count = max(1, min(frame_count, 8))
    interval = max(5, interval)
    frames = []
    with tempfile.TemporaryDirectory(prefix="ai_file_sorter_video_") as tmp:
        duration = probe_duration(path, ffprobe)
        scene_completed = extract_scene_change_frames(path, Path(tmp), ffmpeg, frame_count)
        if duration and not list(Path(tmp).glob("frame_*.png")):
            # 优先按视频时长抽代表帧，比固定间隔更容易覆盖开头、中段和结尾。
            extract_representative_frames(path, Path(tmp), ffmpeg, duration, frame_count)
        pattern = str(Path(tmp) / "frame_%03d.png")
        if not list(Path(tmp).glob("frame_*.png")):
            # 有些视频读不到时长，就退回固定间隔抽帧，至少保留一个可用结果。
            completed = extract_interval_frames(path, ffmpeg, pattern, frame_count, interval)
            if completed.returncode != 0:
                error = completed.stderr.strip()[:500] or scene_completed.stderr.strip()[:500]
                return [{"status": "error", "error": error}]
        for index, frame_path in enumerate(sorted(Path(tmp).glob("frame_*.png")), start=1):
            recommendation = recommend_image(
                frame_path,
                context_text=f"这是视频 {path.name} 的第 {index} 个抽样关键帧，请判断画面内容用于文件分类。",
                model=vision_model,
            )
            frames.append({
                "index": index,
                "timestamp": timestamp_from_frame_name(frame_path),
                "category": recommendation.get("category", ""),
                "subcategory": recommendation.get("subcategory", ""),
                "content_type": recommendation.get("content_type", ""),
                "tags": recommendation.get("tags", []),
                "confidence": recommendation.get("confidence", 0.0),
                "reason": recommendation.get("reason", ""),
            })
    return frames


def probe_duration(path: Path, ffprobe: str | None) -> float | None:
    if not ffprobe:
        return None
    completed = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    try:
        value = float((completed.stdout or "").strip())
    except ValueError:
        return None
    return value if value > 0 else None


def extract_representative_frames(path: Path, output_dir: Path, ffmpeg: str, duration: float, frame_count: int) -> None:
    positions = representative_positions(frame_count)
    for index, ratio in enumerate(positions, start=1):
        timestamp = max(0.0, min(duration * ratio, max(duration - 0.05, 0.0)))
        output = output_dir / f"frame_{index:03d}_{timestamp:.2f}s.png"
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            str(output),
        ]
        subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)


def extract_scene_change_frames(path: Path, output_dir: Path, ffmpeg: str, frame_count: int):
    pattern = str(output_dir / "frame_%03d_scene.png")
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-vf",
        "select='gt(scene,0.35)'",
        "-vsync",
        "vfr",
        "-frames:v",
        str(frame_count),
        pattern,
    ]
    return subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)


def representative_positions(frame_count: int) -> list[float]:
    if frame_count <= len(DEFAULT_FRAME_POSITIONS):
        return DEFAULT_FRAME_POSITIONS[:frame_count]
    extra = [index / (frame_count + 1) for index in range(1, frame_count + 1)]
    values = sorted(set(DEFAULT_FRAME_POSITIONS + extra))
    return values[:frame_count]


def extract_interval_frames(path: Path, ffmpeg: str, pattern: str, frame_count: int, interval: int):
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-vf",
        f"fps=1/{interval}",
        "-frames:v",
        str(frame_count),
        pattern,
    ]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    if completed.returncode == 0 and list(Path(pattern).parent.glob("frame_*.png")):
        return completed
    fallback_command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-vf",
        "fps=1",
        "-frames:v",
        str(frame_count),
        pattern,
    ]
    return subprocess.run(fallback_command, capture_output=True, text=True, timeout=120, check=False)


def timestamp_from_frame_name(path: Path) -> str:
    name = path.stem
    if "_" not in name or not name.endswith("s"):
        return ""
    return name.rsplit("_", 1)[-1]


def transcribe_audio(path: Path) -> dict:
    ffmpeg = find_media_tool("ffmpeg")
    if not ffmpeg:
        return {"text": "", "error": "未找到 ffmpeg，跳过音频转写"}
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return {"text": "", "error": "未安装 faster-whisper，跳过音频转写"}

    model_size = os.environ.get("AI_SORTER_WHISPER_MODEL", "base")
    device = os.environ.get("AI_SORTER_WHISPER_DEVICE", "cpu")
    compute_type = os.environ.get("AI_SORTER_WHISPER_COMPUTE", "int8")
    language = (os.environ.get("AI_SORTER_WHISPER_LANGUAGE") or "").strip() or None
    max_seconds = int(os.environ.get("AI_SORTER_AUDIO_MAX_SECONDS", DEFAULT_AUDIO_MAX_SECONDS))
    max_seconds = max(30, min(max_seconds, 3600))
    with tempfile.TemporaryDirectory(prefix="ai_file_sorter_audio_") as tmp:
        audio_path = Path(tmp) / "audio.wav"
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-t",
            str(max_seconds),
            str(audio_path),
        ]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
        if completed.returncode != 0 or not audio_path.exists():
            return {"text": "", "error": completed.stderr.strip()[:500] or "音频提取失败"}
        model = WhisperModel(model_size, device=device, compute_type=compute_type)
        segments, _info = model.transcribe(str(audio_path), vad_filter=True, language=language)
        text = " ".join(segment.text.strip() for segment in segments if segment.text.strip())
    return {"text": text[:6000], "error": ""}


def build_video_summary(result: dict) -> str:
    lines = ["视频内容理解：", f"模式：{result.get('mode', '')}", f"状态：{result.get('status', '')}"]
    aggregate = result.get("aggregate") or {}
    if aggregate:
        lines.extend([
            "视频级视觉判断：",
            f"主类别：{aggregate.get('category', '')}/{aggregate.get('subcategory', '')}",
            f"内容类型：{aggregate.get('content_type', '')}",
            f"主要标签：{'、'.join(aggregate.get('tags') or [])}",
            f"平均置信度：{aggregate.get('average_confidence')}",
            f"有效关键帧：{aggregate.get('valid_frames')}",
        ])
    frames = result.get("frames") or []
    if frames:
        lines.append("关键帧视觉识别：")
        for frame in frames:
            if frame.get("status") in {"error", "skipped"}:
                lines.append(f"- 关键帧{frame.get('status')}：{frame.get('error', '')}")
                continue
            tags = "、".join(frame.get("tags") or [])
            lines.append(
                f"- 帧{frame.get('index')}({frame.get('timestamp') or '未知时间'}): {frame.get('content_type')}；"
                f"{frame.get('category')}/{frame.get('subcategory')}；"
                f"标签={tags}；置信度={frame.get('confidence')}；依据={frame.get('reason')}"
            )
    transcript = result.get("transcript") or ""
    if transcript:
        lines.extend(["音频转写摘录：", transcript[:3000]])
    if result.get("errors"):
        lines.append("视频理解提示：" + "；".join(result["errors"]))
    return "\n".join(lines).strip()


def aggregate_frame_evidence(frames: list[dict]) -> dict:
    valid_frames = [
        frame for frame in frames
        if frame.get("status") not in {"error", "skipped"}
        and (frame.get("category") or frame.get("content_type") or frame.get("tags"))
    ]
    if not valid_frames:
        return {}

    category_counter = Counter()
    subcategory_counter = Counter()
    type_counter = Counter()
    tag_counter = Counter()
    confidence_sum = 0.0
    confidence_count = 0
    for frame in valid_frames:
        if frame.get("category"):
            category_counter[frame["category"]] += max(float(frame.get("confidence") or 0.0), 0.1)
        if frame.get("subcategory"):
            subcategory_counter[frame["subcategory"]] += max(float(frame.get("confidence") or 0.0), 0.1)
        if frame.get("content_type"):
            type_counter[frame["content_type"]] += 1
        for tag in frame.get("tags") or []:
            tag_counter[str(tag)] += 1
        try:
            confidence_sum += float(frame.get("confidence") or 0.0)
            confidence_count += 1
        except (TypeError, ValueError):
            pass

    return {
        "category": category_counter.most_common(1)[0][0] if category_counter else "",
        "subcategory": subcategory_counter.most_common(1)[0][0] if subcategory_counter else "",
        "content_type": type_counter.most_common(1)[0][0] if type_counter else "",
        "tags": [tag for tag, _count in tag_counter.most_common(10)],
        "average_confidence": round(confidence_sum / confidence_count, 2) if confidence_count else 0.0,
        "valid_frames": len(valid_frames),
    }


def video_result_to_json(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)


def apply_video_policy_env() -> None:
    try:
        from policy_engine import load_policy

        config = (load_policy().get("video_analysis") or {})
    except Exception:
        return
    defaults = {
        "AI_SORTER_VIDEO_FRAMES": config.get("frame_count"),
        "AI_SORTER_VIDEO_FRAME_INTERVAL": config.get("frame_interval_seconds"),
        "AI_SORTER_AUDIO_MAX_SECONDS": config.get("audio_max_seconds"),
        "AI_SORTER_WHISPER_MODEL": config.get("whisper_model"),
        "AI_SORTER_WHISPER_LANGUAGE": config.get("whisper_language"),
    }
    for key, value in defaults.items():
        if value is not None and os.environ.get(key) in {None, ""}:
            os.environ[key] = str(value)
