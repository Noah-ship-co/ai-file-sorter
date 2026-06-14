from semantic_search import SearchChunk, build_highlight, build_match_reason, filter_chunks, lexical_score, query_tokens


def make_chunk(**overrides):
    data = dict(
        chunk_id=1,
        document_id=1,
        chunk_index=0,
        content="这是一个配置文件，包含本地模型参数",
        file_name="policy_config.json",
        file_path=r"D:\file exchange\config\policies.json",
        category="技术文档",
        subcategory="配置文件",
        file_ext=".json",
        risk_level="none",
        ocr_status="skipped",
        ocr_confidence=0.0,
        tags='["配置", "策略"]',
        modified_time=1.0,
        target_policy="normal",
        review_required=False,
        quality_score=None,
    )
    data.update(overrides)
    return SearchChunk(**data)


def test_lexical_score_uses_filename_tags_and_content():
    chunk = make_chunk()
    terms = query_tokens("配置 policy")

    assert lexical_score(chunk, terms) > 0
    assert "配置" in build_highlight(chunk.content, terms)


def test_match_reason_explains_hits():
    chunk = make_chunk()
    reason = build_match_reason(chunk, ["policy", "配置"], semantic=0.5, lexical=0.5)

    assert "语义相似度" in reason
    assert "文件名命中" in reason or "正文命中" in reason


def test_filter_chunks_supports_source_and_review():
    chunks = [make_chunk(), make_chunk(file_path=r"C:\other\a.txt", review_required=True)]

    filtered = filter_chunks(chunks, {"source": "file exchange", "review": False})

    assert len(filtered) == 1
    assert filtered[0].file_name == "policy_config.json"
