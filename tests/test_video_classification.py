from pathlib import Path

from main import repair_video_fallback_recommendation, video_aggregate_recommendation
from organizer import destination_dir_for_recommendation


def test_video_aggregate_recommendation_can_replace_failed_text_model(tmp_path):
    video = tmp_path / "video.mp4"
    profile = {
        "video_understanding": {
            "aggregate": {
                "category": "自然景观",
                "subcategory": "天空与云",
                "content_type": "视频",
                "tags": ["天空", "云"],
                "average_confidence": 0.95,
                "valid_frames": 1,
            }
        }
    }

    recommendation = video_aggregate_recommendation(video, profile)

    assert recommendation is not None
    assert recommendation["method"] == "video_vision_aggregate"
    assert recommendation["category"] == "自然景观"
    assert recommendation["subcategory"] == "天空与云"
    assert recommendation["content_type"] == "视频"
    assert recommendation["confidence"] == 0.95


def test_video_aggregate_result_goes_to_category_dir(tmp_path):
    recommendation = {
        "category": "自然景观",
        "subcategory": "天空与云",
        "confidence": 0.95,
        "method": "video_vision_aggregate",
        "target_policy": "normal",
        "risk_level": "none",
    }

    destination = destination_dir_for_recommendation(tmp_path, recommendation, 0.7)

    assert destination == tmp_path / "自然景观" / "天空与云"


def test_video_without_valid_frame_evidence_still_needs_review(tmp_path):
    video = Path("video.mp4")
    profile = {
        "video_understanding": {
            "aggregate": {
                "category": "",
                "subcategory": "",
                "average_confidence": 0.0,
                "valid_frames": 0,
            }
        }
    }

    assert video_aggregate_recommendation(video, profile) is None


def test_cached_video_fallback_can_be_repaired_from_profile():
    old_recommendation = {
        "content_type": "文档",
        "category": "其他",
        "subcategory": "待确认",
        "confidence": 0.0,
        "method": "metadata_fallback+decision",
        "reason": "本地模型不可用",
        "tags": ["待确认", "mp4"],
        "suggested_path": "/其他/待确认/",
    }
    profile = {
        "video_understanding": {
            "aggregate": {
                "category": "自然景观",
                "subcategory": "天空与云",
                "content_type": "视频",
                "tags": ["天空", "云"],
                "average_confidence": 0.95,
                "valid_frames": 1,
            }
        }
    }

    repaired = repair_video_fallback_recommendation(Path("video.mp4"), old_recommendation, profile)

    assert repaired["method"] == "video_vision_aggregate"
    assert repaired["category"] == "自然景观"
    assert repaired["confidence"] == 0.95
