"""目录监听模块，用轮询方式发现新文件，等文件稳定后再交给整理流程。"""

import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from file_types import SUPPORTED_EXTS


WATCH_STATE_NAME = "watch_state.json"
WATCH_EVENTS_NAME = "watch_events.jsonl"


@dataclass
class WatchCandidate:
    path: Path
    size: int
    modified_time: float
    first_seen: float
    last_seen: float


def watch_roots(
    roots: list[str],
    output_dir: str,
    processor: Callable[[Path], None],
    interval: float = 10.0,
    settle_seconds: float = 8.0,
    once: bool = False,
    process_existing: bool = False,
) -> None:
    state_path = Path(output_dir) / WATCH_STATE_NAME
    event_path = Path(output_dir) / WATCH_EVENTS_NAME
    state_path.parent.mkdir(parents=True, exist_ok=True)
    processed = load_processed(state_path)
    candidates: dict[str, WatchCandidate] = {}

    if not process_existing:
        for root in roots:
            root_path = Path(root)
            if root_path.exists():
                for path in iter_supported_files(root_path):
                    processed.add(str(path.resolve()))
        save_processed(state_path, processed)

    while True:
        now = time.time()
        for root in roots:
            root_path = Path(root)
            if not root_path.exists() or not root_path.is_dir():
                write_event(event_path, "missing_root", root_path, "监听目录不存在")
                continue
            for path in iter_supported_files(root_path):
                resolved = str(path.resolve())
                if resolved in processed:
                    continue
                stat = path.stat()
                candidate = candidates.get(resolved)
                if not candidate:
                    candidates[resolved] = WatchCandidate(path, stat.st_size, stat.st_mtime, now, now)
                    if settle_seconds <= 0:
                        process_candidate(path, resolved, processed, state_path, event_path, processor)
                        candidates.pop(resolved, None)
                    continue
                if stat.st_size != candidate.size or stat.st_mtime != candidate.modified_time:
                    candidates[resolved] = WatchCandidate(path, stat.st_size, stat.st_mtime, candidate.first_seen, now)
                    continue
                if now - candidate.last_seen < settle_seconds:
                    continue
                process_candidate(path, resolved, processed, state_path, event_path, processor)
                candidates.pop(resolved, None)

        if once:
            break
        time.sleep(interval)


def iter_supported_files(root: Path):
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTS:
            yield path


def process_candidate(
    path: Path,
    resolved: str,
    processed: set[str],
    state_path: Path,
    event_path: Path,
    processor: Callable[[Path], None],
) -> None:
    try:
        processor(path)
        processed.add(resolved)
        save_processed(state_path, processed)
        write_event(event_path, "processed", path, "已触发自动处理")
    except Exception as exc:
        write_event(event_path, "failed", path, str(exc))


def load_processed(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return set()
    return set(data.get("processed", []))


def save_processed(path: Path, processed: set[str]) -> None:
    path.write_text(
        json.dumps({"processed": sorted(processed)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def write_event(path: Path, status: str, file_path: Path, message: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "path": str(file_path.resolve(strict=False)),
        "message": message,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
