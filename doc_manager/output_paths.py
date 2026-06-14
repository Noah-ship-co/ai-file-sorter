"""输出目录辅助函数，专门把主结果和诊断报告分开。"""

from pathlib import Path


DIAGNOSTIC_DIR_NAME = "_诊断报告"
CLASSIFICATION_DETAIL_DIR_NAME = "分类详情"


def diagnostic_output_dir(output_dir: str | Path, enabled: bool) -> Path | None:
    if not enabled:
        return None
    root = Path(output_dir)
    path = root / DIAGNOSTIC_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def classification_detail_dir(diagnostic_dir: str | Path | None) -> Path | None:
    if diagnostic_dir is None:
        return None
    path = Path(diagnostic_dir) / CLASSIFICATION_DETAIL_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path
