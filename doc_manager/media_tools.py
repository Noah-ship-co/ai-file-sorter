"""媒体工具查找模块，主要负责找到本机可用的 ffmpeg 和 ffprobe。"""

import os
import shutil
from pathlib import Path


def find_media_tool(name: str) -> str | None:
    direct = shutil.which(name)
    if direct:
        return direct

    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return None
    packages = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
    if not packages.exists():
        return None
    matches = sorted(packages.rglob(f"{name}.exe"), key=lambda item: str(item), reverse=True)
    return str(matches[0]) if matches else None
