"""运行报告模块，把每次扫描/整理的成功、失败和缓存情况写成简短报告。"""

import csv
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class RunStats:
    run_id: str
    command: str
    total: int = 0
    success: int = 0
    failed: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    failures: list[dict] = field(default_factory=list)

    def mark_success(self, cache_hit: bool = False):
        self.success += 1
        if cache_hit:
            self.cache_hits += 1
        else:
            self.cache_misses += 1

    def mark_failed(self, path: str, stage: str, error: str):
        self.failed += 1
        self.failures.append({"file_path": path, "stage": stage, "error": error})


def write_run_report(output_dir: str, stats: RunStats) -> dict[str, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    md_path = root / "run_report.md"
    csv_path = root / "failed_tasks.csv"
    cache_path = root / "cache_report.csv"

    lines = [
        "# 运行报告",
        "",
        f"- 运行 ID：{stats.run_id}",
        f"- 命令：{stats.command}",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 总文件数：{stats.total}",
        f"- 成功：{stats.success}",
        f"- 失败：{stats.failed}",
        f"- 缓存命中：{stats.cache_hits}",
        f"- 缓存未命中：{stats.cache_misses}",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["file_path", "stage", "error"])
        writer.writeheader()
        for failure in stats.failures:
            writer.writerow(failure)

    with cache_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["run_id", "cache_hits", "cache_misses", "success", "failed"])
        writer.writeheader()
        writer.writerow({
            "run_id": stats.run_id,
            "cache_hits": stats.cache_hits,
            "cache_misses": stats.cache_misses,
            "success": stats.success,
            "failed": stats.failed,
        })

    return {"run": md_path, "failed": csv_path, "cache": cache_path}
