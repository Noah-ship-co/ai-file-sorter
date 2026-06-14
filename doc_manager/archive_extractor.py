"""压缩包展开模块，在用户显式开启时把 zip 等压缩文件解压到临时扫描区。"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from file_types import ARCHIVE_EXTS


EXTRACTED_ARCHIVE_DIR_NAME = "_解压压缩包"


def prepare_archive_scan_root(
    root: Path,
    output_dir: Path,
    excluded_roots: set[Path] | None = None,
    enabled: bool = False,
) -> tuple[Path, set[Path], dict]:
    """按需解压压缩包，并返回扫描根目录、排除目录和统计信息。"""
    stats = {
        "enabled": enabled,
        "archives_found": 0,
        "archives_extracted": 0,
        "archives_failed": 0,
        "extract_root": "",
        "errors": [],
    }
    excluded = set(excluded_roots or set())
    if not enabled:
        return root, excluded, stats

    extract_root = output_dir / EXTRACTED_ARCHIVE_DIR_NAME
    stats["extract_root"] = str(extract_root.resolve(strict=False))
    if extract_root.exists():
        shutil.rmtree(extract_root)
    extract_root.mkdir(parents=True, exist_ok=True)
    excluded.add(extract_root)

    archives = list(find_archives(root, excluded))
    stats["archives_found"] = len(archives)
    for archive_path in archives:
        try:
            destination = archive_destination(extract_root, root, archive_path)
            extract_archive(archive_path, destination)
            stats["archives_extracted"] += 1
        except Exception as exc:
            stats["archives_failed"] += 1
            stats["errors"].append(f"{archive_path}: {exc}")

    return extract_root, excluded, stats


def find_archives(root: Path, excluded_roots: set[Path]) -> list[Path]:
    resolved_excluded = {path.resolve(strict=False) for path in excluded_roots}
    archives = []
    for path in root.rglob("*"):
        resolved = path.resolve(strict=False)
        if any(resolved == excluded or excluded in resolved.parents for excluded in resolved_excluded):
            continue
        if path.is_file() and path.suffix.lower() in ARCHIVE_EXTS:
            archives.append(path)
    return archives


def archive_destination(extract_root: Path, scan_root: Path, archive_path: Path) -> Path:
    try:
        relative = archive_path.relative_to(scan_root)
    except ValueError:
        relative = Path(archive_path.name)
    safe_parts = [sanitize_part(part) for part in relative.parts]
    if safe_parts:
        safe_parts[-1] = sanitize_part(Path(safe_parts[-1]).stem)
    else:
        safe_parts = [sanitize_part(archive_path.stem)]
    digest = archive_path.stat().st_mtime_ns & 0xFFFFFFFF
    safe_parts[-1] = f"{safe_parts[-1]}_{digest:08x}"
    return extract_root.joinpath(*safe_parts)


def extract_archive(archive_path: Path, destination: Path) -> None:
    suffix = archive_path.suffix.lower()
    destination.mkdir(parents=True, exist_ok=True)
    if suffix == ".zip":
        extract_zip(archive_path, destination)
        return
    raise ValueError(f"暂不支持自动解压 {suffix}，当前仅支持 .zip")


def extract_zip(archive_path: Path, destination: Path) -> None:
    with zipfile.ZipFile(archive_path) as archive:
        for member in archive.infolist():
            member_path = safe_member_path(destination, member.filename)
            if member.is_dir():
                member_path.mkdir(parents=True, exist_ok=True)
                continue
            member_path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, member_path.open("wb") as target:
                shutil.copyfileobj(source, target)


def safe_member_path(destination: Path, member_name: str) -> Path:
    parts = [sanitize_part(part) for part in Path(member_name).parts if part not in {"", "."}]
    if not parts:
        raise ValueError("压缩包包含空文件名")
    target = destination.joinpath(*parts).resolve(strict=False)
    destination_resolved = destination.resolve(strict=False)
    if target != destination_resolved and destination_resolved not in target.parents:
        raise ValueError(f"压缩包包含不安全路径：{member_name}")
    return target


def sanitize_part(part: str) -> str:
    cleaned = "".join("_" if ch in '<>:"/\\|?*\x00\n\r\t' else ch for ch in str(part)).strip(". ")
    return cleaned or "item"
