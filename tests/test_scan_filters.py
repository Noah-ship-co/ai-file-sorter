from pathlib import Path

from main import exclude_generated_roots, scan_files


def test_parent_output_dir_does_not_exclude_input_files(tmp_path):
    output_root = tmp_path / "review_result_package"
    input_root = output_root / "01_demo_input"
    input_root.mkdir(parents=True)
    sample = input_root / "sample.txt"
    sample.write_text("hello", encoding="utf-8")

    excluded = exclude_generated_roots(input_root, output_root)

    assert excluded == set()
    assert list(scan_files(input_root, excluded)) == [sample]


def test_nested_output_dir_is_excluded(tmp_path):
    input_root = tmp_path / "input"
    output_root = input_root / "classification_results"
    output_root.mkdir(parents=True)
    sample = input_root / "sample.txt"
    generated = output_root / "generated.txt"
    sample.write_text("hello", encoding="utf-8")
    generated.write_text("skip me", encoding="utf-8")

    excluded = exclude_generated_roots(input_root, output_root)

    assert output_root.resolve() in excluded
    assert list(scan_files(input_root, excluded)) == [sample]
