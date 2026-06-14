from decision_engine import make_decision


def test_image_empty_ocr_does_not_force_rescan_when_vision_classified():
    decision = make_decision(
        {
            "content_type": "照片",
            "category": "人物",
            "subcategory": "名人",
            "confidence": 0.82,
            "method": "local_llm",
            "reason": "视觉模型识别为人物照片",
            "tags": ["人物"],
            "suggested_path": "/人物/名人/",
        },
        {
            "file_ext": ".png",
            "content_hash": "abc",
            "ocr_status": "failed",
            "ocr_error": "empty_result",
            "ocr_confidence": 0.0,
            "image_quality": {"is_image": True, "quality_score": 0.75, "issues": []},
            "sensitive": {"risk_level": "none"},
            "combined_text": "视觉模型识别为人物照片",
        },
    )

    assert decision["target_policy"] == "normal"
    assert decision["review_required"] is False
    assert "图片 OCR 未识别到文字" in decision["reason"]


def test_document_ocr_failure_still_requests_rescan():
    decision = make_decision(
        {
            "content_type": "文档",
            "category": "其他",
            "subcategory": "待确认",
            "confidence": 0.82,
            "method": "local_llm",
            "reason": "扫描文档",
            "tags": [],
            "suggested_path": "/其他/待确认/",
        },
        {
            "file_ext": ".pdf",
            "content_hash": "abc",
            "ocr_status": "failed",
            "ocr_error": "ocr_error",
            "ocr_confidence": 0.0,
            "image_quality": {"is_image": False},
            "sensitive": {"risk_level": "none"},
            "combined_text": "",
        },
    )

    assert decision["target_policy"] == "rescan"
    assert decision["review_required"] is True


def test_keyword_only_high_sensitive_report_goes_to_review_not_security():
    decision = make_decision(
        {
            "content_type": "技术文档",
            "category": "技术文档",
            "subcategory": "项目报告",
            "confidence": 0.95,
            "method": "local_llm",
            "reason": "项目评审报告",
            "tags": ["项目"],
            "suggested_path": "/技术文档/项目报告/",
        },
        {
            "file_ext": ".md",
            "content_hash": "report",
            "ocr_status": "skipped",
            "image_quality": {"is_image": False},
            "combined_text": "项目报告中说明合同和病历识别能力",
            "sensitive": {
                "risk_level": "high",
                "matches": [
                    {"type": "合同", "count": 2, "samples": []},
                    {"type": "病历", "count": 2, "samples": []},
                ],
                "summary": "发现合同、病历，风险等级：high",
                "context_review": {"recommended_action": "人工复核"},
            },
        },
    )

    assert decision["target_policy"] == "review"
    assert decision["review_required"] is True


def test_concrete_sensitive_sample_still_goes_to_security():
    decision = make_decision(
        {
            "content_type": "文档",
            "category": "工作文档",
            "subcategory": "个人资料",
            "confidence": 0.95,
            "method": "local_llm",
            "reason": "个人资料",
            "tags": ["隐私"],
            "suggested_path": "/工作文档/个人资料/",
        },
        {
            "file_ext": ".txt",
            "content_hash": "private",
            "ocr_status": "skipped",
            "image_quality": {"is_image": False},
            "combined_text": "身份证号",
            "sensitive": {
                "risk_level": "critical",
                "matches": [{"type": "身份证号", "count": 1, "samples": ["110***********123"]}],
                "summary": "发现身份证号，风险等级：critical",
            },
        },
    )

    assert decision["target_policy"] == "security"
