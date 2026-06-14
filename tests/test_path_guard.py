from pathlib import Path

import pytest

from path_guard import ensure_allowed_path, is_within


def test_allowed_path_accepts_child(tmp_path):
    child = tmp_path / "a" / "file.txt"
    policy = {"allowed_roots": [str(tmp_path)]}

    assert ensure_allowed_path(child, policy) == child.resolve(strict=False)


def test_allowed_path_rejects_outside(tmp_path):
    outside = tmp_path.parent / "outside.txt"
    policy = {"allowed_roots": [str(tmp_path)]}

    with pytest.raises(ValueError, match="不在允许根目录"):
        ensure_allowed_path(outside, policy, "预览文件")


def test_is_within_handles_root_itself(tmp_path):
    assert is_within(tmp_path, tmp_path)
    assert is_within(tmp_path / "child.txt", tmp_path)
