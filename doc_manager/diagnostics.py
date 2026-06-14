"""环境诊断模块，用来检查依赖、模型、ffmpeg、数据库和策略配置是否能正常工作。"""

import importlib.util
import json
import urllib.request
from pathlib import Path

from database import cache_stats, connect_db, init_db
from media_tools import find_media_tool
from policy_engine import expand_policy_path, load_policy


PACKAGE_CHECKS = [
    ("fastapi", "Web 服务"),
    ("uvicorn", "Web 服务运行器"),
    ("cryptography", "加密保险箱"),
    ("sentence_transformers", "语义向量与重排模型"),
    ("transformers", "Transformer 模型运行时"),
    ("torch", "深度学习运行时"),
    ("faiss", "向量索引"),
    ("jieba", "中文分词"),
    ("fitz", "PDF 解析"),
    ("docx", "Word 解析"),
    ("openpyxl", "Excel 解析"),
    ("paddleocr", "重型 OCR"),
]


def collect_diagnostics(db_path: str = "data/docs.db") -> dict:
    checks = []
    policy = load_policy()
    checks.append(check("策略配置", "ok", "已加载 config/policies.json", "policy"))

    for root in policy.get("allowed_roots", []):
        path = expand_policy_path(root)
        if not path.exists() and is_transient_allowed_root(path):
            continue
        checks.append(check(f"允许根目录 {root}", "ok" if path.exists() else "warn", "存在" if path.exists() else "目录不存在", "policy"))

    for package, label in PACKAGE_CHECKS:
        available = importlib.util.find_spec(package) is not None
        checks.append(check(package, "ok" if available else "warn", "已安装" if available else "未安装", label))

    for command, label in [("ollama", "本地模型"), ("ffmpeg", "视频关键帧/音频抽取"), ("ffprobe", "音视频解析")]:
        path = find_media_tool(command)
        checks.append(check(command, "ok" if path else "warn", path or "未找到可执行文件", label))

    checks.extend(database_checks(db_path))
    checks.append(ollama_service_check())
    return {
        "status": overall_status(checks),
        "checks": checks,
    }


def is_transient_allowed_root(path: Path) -> bool:
    parts = {part.lower() for part in path.parts}
    return "temp" in parts or "tmp" in parts


def database_checks(db_path: str) -> list[dict]:
    conn = connect_db(db_path)
    init_db(conn)
    try:
        stats = cache_stats(conn)
        return [
            check("SQLite 数据库", "ok", str(Path(db_path).resolve(strict=False)), "database"),
            check("缓存记录", "ok", str(stats.get("total", 0)), "database"),
        ]
    finally:
        conn.close()


def ollama_service_check() -> dict:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as response:
            status = "ok" if response.status == 200 else "warn"
            body = response.read().decode("utf-8", errors="ignore")
            data = json.loads(body or "{}")
            models = [item.get("name", "") for item in data.get("models", []) if item.get("name")]
            message = "、".join(models[:10]) if models else "服务在线，未读取到模型列表"
    except Exception:
        status = "warn"
        message = "本地模型服务未启动或端口不可访问；可在桌面 GUI 点击“启动 Ollama”"
    return check("Ollama 本地服务", status, message, "local_model")


def check(name: str, status: str, message: str, group: str) -> dict:
    return {
        "name": name,
        "status": status,
        "message": message,
        "group": group,
    }


def overall_status(checks: list[dict]) -> str:
    if any(item.get("status") == "error" for item in checks):
        return "error"
    if any(item.get("status") == "warn" for item in checks):
        return "warn"
    return "ok"
