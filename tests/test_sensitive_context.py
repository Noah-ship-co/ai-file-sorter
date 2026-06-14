from sensitive_context import merge_risk, redact_matches, redact_sensitive_text


def test_high_rule_risk_cannot_be_downgraded():
    assert merge_risk("high", "low", likely_real=False) == "high"
    assert merge_risk("critical", "none", likely_real=False) == "critical"


def test_sensitive_prompt_redaction_masks_values():
    text = "手机号 13812345678 password=abcdefg token: xyz"
    redacted = redact_sensitive_text(text)

    assert "13812345678" not in redacted
    assert "abcdefg" not in redacted
    assert "[手机号已脱敏]" in redacted


def test_redact_matches_masks_common_fields():
    matches = [{"type": "token", "value": "secret"}, {"type": "phone", "text": "13812345678"}]

    redacted = redact_matches(matches)

    assert redacted[0]["value"] == "[已脱敏]"
    assert redacted[1]["text"] == "[已脱敏]"
