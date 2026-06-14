from ocr_engine import OCRResult
from profile_builder import normalize_image_ocr_result


def test_image_empty_ocr_result_becomes_no_text():
    result = normalize_image_ocr_result(
        OCRResult("", "", [], 0.0, "pp_ocr_v5", "failed", "pp_ocr_v5: empty_result")
    )

    assert result.status == "no_text"
    assert result.error == ""


def test_image_real_ocr_failure_stays_failed():
    result = normalize_image_ocr_result(
        OCRResult("", "", [], 0.0, "pp_ocr_v5", "failed", "model crashed")
    )

    assert result.status == "failed"
    assert result.error == "model crashed"
