"""本地桌面 GUI，给不熟悉命令行的用户提供一个双击可用的入口。"""

from __future__ import annotations

import queue
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import BooleanVar, DoubleVar, IntVar, StringVar, Tk, filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from database import connect_db, init_db, save_user_feedback
from organizer import STAGING_DIR, file_hash, load_sort_plan, publish_staging_area


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MAIN_SCRIPT = PROJECT_ROOT / "doc_manager" / "main.py"
OLLAMA_SCRIPT = PROJECT_ROOT / "scripts" / "start_ollama.ps1"
INSTALL_SCRIPT = PROJECT_ROOT / "scripts" / "install_local.ps1"
DEFAULT_DB = PROJECT_ROOT / "data" / "docs.db"
DEFAULT_OUTPUT = PROJECT_ROOT / "classification_results"
DEFAULT_CLASSIFIED = PROJECT_ROOT / "classified_output"
GUI_SETTINGS_PATH = PROJECT_ROOT / "data" / "gui_settings.json"
DIAGNOSTIC_DIR_NAME = "_诊断报告"
SYSTEM_OUTPUT_DIR_NAME = "_系统输出"
PADDLE_MODEL_CACHE = Path.home() / ".paddlex" / "official_models"
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
GENERATED_OUTPUT_FILES = {
    "classification_results.csv",
    "classification_results.jsonl",
    "sort_plan.csv",
    "sort_plan.jsonl",
    "apply_report.csv",
    "apply_report.jsonl",
    "undo_report.csv",
    "undo_report.jsonl",
}


@dataclass
class CommandSpec:
    title: str
    args: list[str]
    long_running: bool = False
    display_args: list[str] | None = None
    env_overrides: dict[str, str] | None = None


def python_command(*args: str, db_path: str | Path = DEFAULT_DB) -> list[str]:
    return [sys.executable, str(MAIN_SCRIPT), "--db", str(db_path), *args]


def redact_password_args(args: list[str]) -> list[str]:
    redacted = list(args)
    for index, value in enumerate(redacted[:-1]):
        if value == "--password":
            redacted[index + 1] = "******"
    return redacted


def powershell_script_command(script_path: str | Path) -> list[str]:
    escaped = str(script_path).replace("'", "''")
    return [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; & '{escaped}'",
    ]


def latest_plan_file(output_dir: str | Path) -> Path | None:
    root = Path(output_dir)
    candidates = sorted(root.glob("**/sort_plan.jsonl"), key=lambda item: item.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["FILE_SORTER_PYTHON"] = sys.executable
    return env


def load_gui_settings() -> dict:
    if not GUI_SETTINGS_PATH.exists():
        return {}
    try:
        data = json.loads(GUI_SETTINGS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_gui_settings(settings: dict) -> None:
    GUI_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    GUI_SETTINGS_PATH.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")


def bool_setting(settings: dict, key: str, default: bool) -> bool:
    value = settings.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return bool(value)


def is_port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def next_available_port(host: str, preferred_port: int, limit: int = 50) -> int:
    for port in range(preferred_port, preferred_port + limit):
        if is_port_available(host, port):
            return port
    raise RuntimeError(f"没有找到可用端口：{preferred_port}-{preferred_port + limit - 1}")


def paths_equal(left: str | Path, right: str | Path) -> bool:
    return Path(left).resolve(strict=False) == Path(right).resolve(strict=False)


def system_output_dir(output_dir: str | Path, classified_dir: str | Path) -> Path:
    output_path = Path(output_dir)
    if paths_equal(output_path, classified_dir):
        return output_path / SYSTEM_OUTPUT_DIR_NAME
    return output_path


def clean_log_text(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text)


class DesktopApp:
    def __init__(self, root: Tk):
        self.root = root
        self.root.title("本地 AI 文件整理器")
        self.root.geometry("1080x760")
        self.root.minsize(960, 680)

        self.worker: threading.Thread | None = None
        self.process: subprocess.Popen | None = None
        self.server_process: subprocess.Popen | None = None
        self.output_queue: queue.Queue[str] = queue.Queue()

        settings = load_gui_settings()
        self.input_dir = StringVar(value=str(settings.get("input_dir") or PROJECT_ROOT))
        self.output_dir = StringVar(value=str(settings.get("output_dir") or DEFAULT_OUTPUT))
        self.classified_dir = StringVar(value=str(settings.get("classified_dir") or DEFAULT_CLASSIFIED))
        self.db_path = StringVar(value=str(settings.get("db_path") or DEFAULT_DB))
        self.plan_path = StringVar(value=str(settings.get("plan_path") or ""))
        self.ocr_engine = StringVar(value=str(settings.get("ocr_engine") or "auto"))
        self.video_mode = StringVar(value=str(settings.get("video_mode") or "keyframes"))
        self.video_strength = StringVar(value=str(settings.get("video_strength") or "balanced"))
        self.port = IntVar(value=int(settings.get("port") or 8765))
        self.min_confidence = DoubleVar(value=float(settings.get("min_confidence") or 0.70))
        self.no_llm = BooleanVar(value=bool_setting(settings, "no_llm", False))
        self.incremental = BooleanVar(value=bool_setting(settings, "incremental", True))
        self.staging = BooleanVar(value=bool_setting(settings, "staging", True))
        self.move_files = BooleanVar(value=bool_setting(settings, "move_files", False))
        self.diagnostic_reports = BooleanVar(value=bool_setting(settings, "diagnostic_reports", False))
        self.extract_archives = BooleanVar(value=bool_setting(settings, "extract_archives", False))
        self.search_query = StringVar(value=str(settings.get("search_query") or ""))
        self.search_limit = IntVar(value=int(settings.get("search_limit") or 10))
        self.search_use_index = BooleanVar(value=bool_setting(settings, "search_use_index", True))
        self.search_rerank = BooleanVar(value=bool_setting(settings, "search_rerank", True))
        self.search_group_docs = BooleanVar(value=bool_setting(settings, "search_group_docs", True))
        self.schedule_job_action = StringVar(value=str(settings.get("schedule_job_action") or "plan"))
        self.schedule_run_at = StringVar(value=str(settings.get("schedule_run_at") or ""))
        self.schedule_interval_minutes = DoubleVar(value=float(settings.get("schedule_interval_minutes") or 60))
        self.schedule_priority = IntVar(value=int(settings.get("schedule_priority") or 50))
        self.scheduler_process: subprocess.Popen | None = None

        self.build_layout()
        self.root.after(150, self.drain_output_queue)
        self.log("桌面 GUI 已启动。先选择待整理目录，再点击“扫描分类”或“生成整理计划”。\n")
        self.ensure_database_ready(show_message=False)

    def build_layout(self) -> None:
        style = ttk.Style()
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 16, "bold"))
        style.configure("Hint.TLabel", foreground="#526070")

        container = ttk.Frame(self.root, padding=16)
        container.pack(fill="both", expand=True)

        ttk.Label(container, text="本地 AI 文件整理器", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            container,
            text="这个窗口会调用项目现有能力：文件画像、OCR、视觉模型、分类计划、复核整理和本机工作台。",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(4, 14))

        settings = ttk.LabelFrame(container, text="目录与运行设置", padding=12)
        settings.pack(fill="x")
        self.path_row(settings, 0, "待整理目录", self.input_dir, self.choose_input_dir)
        self.path_row(settings, 1, "结果输出目录", self.output_dir, lambda: self.choose_dir(self.output_dir))
        self.path_row(settings, 2, "实际分类目录", self.classified_dir, lambda: self.choose_dir(self.classified_dir))
        self.path_row(settings, 3, "数据库文件", self.db_path, self.choose_db_file)
        self.path_row(settings, 4, "整理计划文件", self.plan_path, self.choose_plan_file)

        options = ttk.Frame(settings)
        options.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        options.columnconfigure(9, weight=1)
        ttk.Label(options, text="OCR").grid(row=0, column=0, padx=(0, 6))
        ttk.Combobox(
            options,
            textvariable=self.ocr_engine,
            values=("auto", "paddleocr_vl", "none"),
            width=16,
            state="readonly",
        ).grid(row=0, column=1, padx=(0, 14))
        ttk.Label(options, text="视频理解").grid(row=0, column=2, padx=(0, 6))
        ttk.Combobox(
            options,
            textvariable=self.video_mode,
            values=("off", "metadata", "keyframes", "full"),
            width=12,
            state="readonly",
        ).grid(row=0, column=3, padx=(0, 14))
        ttk.Label(options, text="视频识别强度").grid(row=0, column=4, padx=(0, 6))
        ttk.Combobox(
            options,
            textvariable=self.video_strength,
            values=("fast", "balanced", "accurate", "max"),
            width=10,
            state="readonly",
        ).grid(row=0, column=5, padx=(0, 14))
        ttk.Label(options, text="最低置信度").grid(row=0, column=6, padx=(0, 6))
        ttk.Spinbox(options, textvariable=self.min_confidence, from_=0.1, to=0.99, increment=0.05, width=7).grid(row=0, column=7, padx=(0, 14))
        ttk.Checkbutton(options, text="增量缓存", variable=self.incremental).grid(row=1, column=0, padx=(0, 10), pady=(8, 0), sticky="w")
        ttk.Checkbutton(options, text="不用本地大模型", variable=self.no_llm).grid(row=1, column=1, padx=(0, 10), pady=(8, 0), sticky="w")
        ttk.Checkbutton(options, text="先放暂存区", variable=self.staging).grid(row=1, column=2, padx=(0, 10), pady=(8, 0), sticky="w")
        ttk.Checkbutton(options, text="移动原文件", variable=self.move_files).grid(row=1, column=3, sticky="w", pady=(8, 0))
        ttk.Checkbutton(options, text="生成诊断报告目录", variable=self.diagnostic_reports).grid(row=1, column=4, sticky="w", pady=(8, 0))
        ttk.Checkbutton(options, text="自动解压 ZIP", variable=self.extract_archives).grid(row=1, column=5, columnspan=2, sticky="w", pady=(8, 0))

        actions = ttk.LabelFrame(container, text="常用操作", padding=12)
        actions.pack(fill="x", pady=12)
        for index in range(8):
            actions.columnconfigure(index, weight=1)
        ttk.Button(actions, text="环境诊断", command=self.run_doctor).grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="扫描分类", style="Primary.TButton", command=self.run_scan).grid(row=0, column=1, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="生成整理计划", style="Primary.TButton", command=self.run_plan).grid(row=0, column=2, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="应用整理计划", command=self.run_apply).grid(row=0, column=3, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="启动工作台", command=self.start_workbench).grid(row=0, column=4, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="打开工作台", command=self.open_workbench).grid(row=0, column=5, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="停止当前任务", command=self.stop_current_process).grid(row=0, column=6, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="打开结果目录", command=lambda: self.open_path(self.effective_output_dir())).grid(row=1, column=0, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="打开分类目录", command=lambda: self.open_path(self.classified_dir.get())).grid(row=1, column=1, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="打开项目目录", command=lambda: self.open_path(PROJECT_ROOT)).grid(row=1, column=2, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="查找最新计划", command=self.fill_latest_plan).grid(row=1, column=3, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="启动 Ollama", command=self.start_ollama_service).grid(row=1, column=4, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="安装依赖", command=self.install_dependencies).grid(row=1, column=5, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="清除分类缓存", command=self.clear_project_cache).grid(row=1, column=6, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="清除模型缓存", command=self.clear_model_cache).grid(row=1, column=7, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="清除结果文件", command=self.clear_output_files).grid(row=2, column=0, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="回滚上次应用", command=self.run_undo).grid(row=2, column=1, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="清空日志", command=lambda: self.log_box.delete("1.0", "end")).grid(row=2, column=2, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="加密文件", command=self.encrypt_file_with_vault).grid(row=2, column=3, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="解密文件(夹)", command=self.decrypt_file_with_vault).grid(row=2, column=4, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="加密文件夹", command=self.encrypt_folder_with_vault).grid(row=2, column=5, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="打开暂存区", command=self.open_staging_dir).grid(row=2, column=6, sticky="ew", padx=4, pady=4)
        ttk.Button(actions, text="确认暂存区", style="Primary.TButton", command=self.publish_staging_dir).grid(row=2, column=7, sticky="ew", padx=4, pady=4)

        schedule_frame = ttk.LabelFrame(container, text="定时任务与后台调度", padding=12)
        schedule_frame.pack(fill="x", pady=(0, 12))
        for index in range(9):
            schedule_frame.columnconfigure(index, weight=1)
        ttk.Label(schedule_frame, text="任务").grid(row=0, column=0, sticky="w", padx=(0, 6))
        ttk.Combobox(
            schedule_frame,
            textvariable=self.schedule_job_action,
            values=("scan", "plan", "apply-plan", "publish-staging", "cache-clear", "audit-report", "index-build", "retry-failed"),
            width=16,
            state="readonly",
        ).grid(row=0, column=1, sticky="ew", padx=(0, 8))
        ttk.Label(schedule_frame, text="首次运行时间").grid(row=0, column=2, sticky="w", padx=(0, 6))
        ttk.Entry(schedule_frame, textvariable=self.schedule_run_at, width=22).grid(row=0, column=3, sticky="ew", padx=(0, 8))
        ttk.Label(schedule_frame, text="间隔(分钟)").grid(row=0, column=4, sticky="w", padx=(0, 6))
        ttk.Spinbox(schedule_frame, textvariable=self.schedule_interval_minutes, from_=0, to=10080, increment=5, width=8).grid(row=0, column=5, sticky="ew", padx=(0, 8))
        ttk.Label(schedule_frame, text="优先级").grid(row=0, column=6, sticky="w", padx=(0, 6))
        ttk.Spinbox(schedule_frame, textvariable=self.schedule_priority, from_=1, to=100, increment=1, width=6).grid(row=0, column=7, sticky="ew", padx=(0, 8))
        ttk.Button(schedule_frame, text="加入定时队列", style="Primary.TButton", command=self.add_scheduled_job).grid(row=0, column=8, sticky="ew", padx=4)
        ttk.Button(schedule_frame, text="启动调度器", command=self.start_scheduler).grid(row=1, column=0, sticky="ew", padx=4, pady=(8, 0))
        ttk.Button(schedule_frame, text="停止调度器", command=self.stop_scheduler).grid(row=1, column=1, sticky="ew", padx=4, pady=(8, 0))
        ttk.Button(schedule_frame, text="查看队列", command=self.list_queue_jobs).grid(row=1, column=2, sticky="ew", padx=4, pady=(8, 0))
        ttk.Button(schedule_frame, text="查看历史", command=self.show_queue_history).grid(row=1, column=3, sticky="ew", padx=4, pady=(8, 0))
        ttk.Label(schedule_frame, text="首次运行时间可留空表示立即；间隔为 0 表示只执行一次。", style="Hint.TLabel").grid(row=1, column=4, columnspan=5, sticky="w", padx=4, pady=(8, 0))

        search_frame = ttk.LabelFrame(container, text="知识库语义检索（Embedding + Rerank）", padding=12)
        search_frame.pack(fill="x", pady=(0, 12))
        search_frame.columnconfigure(1, weight=1)
        ttk.Label(search_frame, text="检索词").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(search_frame, textvariable=self.search_query).grid(row=0, column=1, sticky="ew", padx=(0, 8))
        ttk.Label(search_frame, text="条数").grid(row=0, column=2, sticky="w", padx=(0, 6))
        ttk.Spinbox(search_frame, textvariable=self.search_limit, from_=1, to=100, increment=1, width=6).grid(row=0, column=3, padx=(0, 8))
        ttk.Checkbutton(search_frame, text="持久化索引", variable=self.search_use_index).grid(row=0, column=4, padx=(0, 8))
        ttk.Checkbutton(search_frame, text="Rerank 重排", variable=self.search_rerank).grid(row=0, column=5, padx=(0, 8))
        ttk.Checkbutton(search_frame, text="按文件聚合", variable=self.search_group_docs).grid(row=0, column=6, padx=(0, 8))
        ttk.Button(search_frame, text="构建索引", command=self.build_faiss_index).grid(row=0, column=7, sticky="ew", padx=4)
        ttk.Button(search_frame, text="查看索引", command=self.show_faiss_index_status).grid(row=0, column=8, sticky="ew", padx=4)
        ttk.Button(search_frame, text="语义搜索", style="Primary.TButton", command=self.run_semantic_search).grid(row=0, column=9, sticky="ew", padx=4)

        log_frame = ttk.LabelFrame(container, text="运行日志", padding=8)
        log_frame.pack(fill="both", expand=True)
        self.log_box = ScrolledText(log_frame, height=18, wrap="word", font=("Consolas", 10))
        self.log_box.pack(fill="both", expand=True)

    def path_row(self, parent: ttk.Frame, row: int, label: str, variable: StringVar, command) -> None:
        parent.columnconfigure(1, weight=1)
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 10))
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", pady=4)
        ttk.Button(parent, text="选择", command=command).grid(row=row, column=2, sticky="ew", pady=4, padx=(8, 0))

    def choose_input_dir(self) -> None:
        self.choose_dir(self.input_dir)

    def choose_dir(self, variable: StringVar) -> None:
        selected = filedialog.askdirectory(initialdir=variable.get() or str(PROJECT_ROOT))
        if selected:
            variable.set(selected)
            self.save_settings()

    def choose_db_file(self) -> None:
        selected = filedialog.asksaveasfilename(
            initialdir=str(Path(self.db_path.get()).parent),
            initialfile=Path(self.db_path.get()).name,
            defaultextension=".db",
            filetypes=(("SQLite 数据库", "*.db"), ("所有文件", "*.*")),
        )
        if selected:
            self.db_path.set(selected)
            self.save_settings()

    def choose_plan_file(self) -> None:
        selected = filedialog.askopenfilename(
            initialdir=self.output_dir.get() or str(PROJECT_ROOT),
            filetypes=(("整理计划", "sort_plan.jsonl"), ("JSONL", "*.jsonl"), ("所有文件", "*.*")),
        )
        if selected:
            self.plan_path.set(selected)
            self.save_settings()

    def validate_dir(self, value: str, title: str) -> bool:
        if not value.strip():
            messagebox.showwarning(title, f"请先选择{title}。")
            return False
        return True

    def effective_output_dir(self) -> Path:
        return system_output_dir(self.output_dir.get(), self.classified_dir.get())

    def effective_db_path(self) -> Path:
        db_value = Path(self.db_path.get().strip())
        output_path = Path(self.output_dir.get())
        classified_path = Path(self.classified_dir.get())
        if paths_equal(output_path, classified_path) and paths_equal(db_value.parent, classified_path):
            return self.effective_output_dir() / db_value.name
        return db_value

    def ensure_database_ready(self, show_message: bool = True) -> bool:
        db_value = str(self.effective_db_path())
        if not db_value:
            messagebox.showwarning("数据库文件", "请先选择或填写数据库文件路径。")
            return False
        try:
            conn = connect_db(db_value)
            init_db(conn)
            conn.close()
        except Exception as exc:
            messagebox.showerror("数据库初始化失败", str(exc))
            return False
        if show_message:
            self.log(f"数据库已准备好：{Path(db_value).resolve(strict=False)}\n")
        return True

    def common_model_args(self) -> list[str]:
        args = ["--ocr-engine", self.ocr_engine.get(), "--video-analysis", self.video_mode.get()]
        if self.no_llm.get():
            args.append("--no-llm")
        if self.incremental.get():
            args.append("--incremental")
        if self.diagnostic_reports.get():
            args.append("--diagnostic-reports")
        if self.extract_archives.get():
            args.append("--extract-archives")
        return args

    def video_strength_env(self) -> dict[str, str]:
        presets = {
            "fast": {
                "AI_SORTER_VIDEO_FRAMES": "2",
                "AI_SORTER_VIDEO_FRAME_INTERVAL": "60",
                "AI_SORTER_AUDIO_MAX_SECONDS": "120",
            },
            "balanced": {
                "AI_SORTER_VIDEO_FRAMES": "4",
                "AI_SORTER_VIDEO_FRAME_INTERVAL": "30",
                "AI_SORTER_AUDIO_MAX_SECONDS": "600",
            },
            "accurate": {
                "AI_SORTER_VIDEO_FRAMES": "6",
                "AI_SORTER_VIDEO_FRAME_INTERVAL": "15",
                "AI_SORTER_AUDIO_MAX_SECONDS": "1200",
            },
            "max": {
                "AI_SORTER_VIDEO_FRAMES": "8",
                "AI_SORTER_VIDEO_FRAME_INTERVAL": "5",
                "AI_SORTER_AUDIO_MAX_SECONDS": "3600",
            },
        }
        return presets.get(self.video_strength.get(), presets["balanced"])

    def diagnostic_report_dir(self) -> Path:
        return self.effective_output_dir() / DIAGNOSTIC_DIR_NAME

    def run_doctor(self) -> None:
        if not self.ensure_database_ready():
            return
        self.start_command(CommandSpec("环境诊断", python_command("doctor", db_path=self.effective_db_path())))

    def clear_project_cache(self) -> None:
        if not self.ensure_database_ready():
            return
        confirmed = messagebox.askyesno(
            "清除分类缓存",
            "这会清空数据库里的 file_cache。下次扫描会重新执行 OCR、视觉识别和分类，但不会删除系统输出文件。是否继续？",
        )
        if not confirmed:
            return
        self.start_command(CommandSpec("清除分类缓存", python_command("cache", "clear", db_path=self.effective_db_path())))

    def clear_output_files(self) -> None:
        output_dir = self.effective_output_dir()
        confirmed = messagebox.askyesno(
            "清除结果文件",
            f"这会删除系统输出目录中的计划、分类记录和执行报告，但不会删除 docs.db，也不会删除已分类文件。\n{output_dir}\n是否继续？",
        )
        if not confirmed:
            return
        deleted = 0
        for name in GENERATED_OUTPUT_FILES:
            path = output_dir / name
            if path.exists():
                path.unlink()
                deleted += 1
        self.plan_path.set("")
        self.save_settings()
        self.log(f"已清除结果文件：{deleted} 个，目录：{output_dir}\n")

    def clear_model_cache(self) -> None:
        confirmed = messagebox.askyesno(
            "清除模型缓存",
            f"这会删除 PaddleOCR/PaddleX 已下载模型目录：\n{PADDLE_MODEL_CACHE}\n下次 OCR 会重新下载模型。是否继续？",
        )
        if not confirmed:
            return
        try:
            if PADDLE_MODEL_CACHE.exists():
                shutil.rmtree(PADDLE_MODEL_CACHE)
                self.log(f"已清除模型缓存：{PADDLE_MODEL_CACHE}\n")
            else:
                self.log(f"模型缓存目录不存在：{PADDLE_MODEL_CACHE}\n")
        except Exception as exc:
            messagebox.showerror("清除模型缓存失败", str(exc))

    def start_ollama_service(self) -> None:
        if not OLLAMA_SCRIPT.exists():
            messagebox.showerror("启动 Ollama", f"未找到启动脚本：{OLLAMA_SCRIPT}")
            return
        self.start_command(CommandSpec("启动 Ollama", powershell_script_command(OLLAMA_SCRIPT)))

    def install_dependencies(self) -> None:
        if not INSTALL_SCRIPT.exists():
            messagebox.showerror("安装依赖", f"未找到安装脚本：{INSTALL_SCRIPT}")
            return
        confirmed = messagebox.askyesno(
            "安装依赖",
            "将使用当前 Python 环境执行 pip install -r requirements.txt，可能需要较长时间。是否继续？",
        )
        if not confirmed:
            return
        self.start_command(CommandSpec("安装依赖", powershell_script_command(INSTALL_SCRIPT), long_running=True))

    def ask_vault_password(self, title: str) -> str | None:
        password = simpledialog.askstring(title, "请输入保险箱密码：", show="*", parent=self.root)
        if password is None:
            return None
        if not password:
            messagebox.showwarning(title, "密码不能为空。")
            return None
        confirm = simpledialog.askstring(title, "请再次输入密码：", show="*", parent=self.root)
        if confirm is None:
            return None
        if password != confirm:
            messagebox.showwarning(title, "两次输入的密码不一致。")
            return None
        return password

    def encrypt_file_with_vault(self) -> None:
        if not self.ensure_database_ready():
            return
        source = filedialog.askopenfilename(
            title="选择要加密的文件",
            initialdir=self.classified_dir.get() or self.input_dir.get() or str(PROJECT_ROOT),
            filetypes=(("所有文件", "*.*"),),
        )
        if not source:
            return
        self.encrypt_selected_path_with_vault(source, "加密文件")

    def encrypt_folder_with_vault(self) -> None:
        if not self.ensure_database_ready():
            return
        source = filedialog.askdirectory(
            title="选择要加密的文件夹",
            initialdir=self.classified_dir.get() or self.input_dir.get() or str(PROJECT_ROOT),
        )
        if not source:
            return
        self.encrypt_selected_path_with_vault(source, "加密文件夹")

    def encrypt_selected_path_with_vault(self, source: str, title: str) -> None:
        output_dir = filedialog.askdirectory(
            title="选择保险箱输出目录",
            initialdir=self.classified_dir.get() or self.output_dir.get() or str(PROJECT_ROOT),
        )
        if not output_dir:
            return
        password = self.ask_vault_password(title)
        if password is None:
            return
        delete_original = messagebox.askyesno(
            title,
            "加密完成后是否删除原始内容？\n\n建议第一次使用时选择“否”，确认 .vault 文件可解密后再手动处理原始内容。",
        )
        args = python_command(
            "vault",
            "encrypt",
            source,
            "--password",
            password,
            "--output-dir",
            output_dir,
            db_path=self.effective_db_path(),
        )
        if delete_original:
            args.append("--delete-original")
        self.start_command(CommandSpec(title, args, display_args=redact_password_args(args)))

    def decrypt_file_with_vault(self) -> None:
        if not self.ensure_database_ready():
            return
        source = filedialog.askopenfilename(
            title="选择要解密的 .vault 文件",
            initialdir=self.classified_dir.get() or self.output_dir.get() or str(PROJECT_ROOT),
            filetypes=(("保险箱文件", "*.vault"), ("所有文件", "*.*")),
        )
        if not source:
            return
        output_dir = filedialog.askdirectory(
            title="选择解密输出目录",
            initialdir=Path(source).parent,
        )
        if not output_dir:
            return
        password = simpledialog.askstring("解密文件(夹)", "请输入保险箱密码：", show="*", parent=self.root)
        if password is None:
            return
        if not password:
            messagebox.showwarning("解密文件(夹)", "密码不能为空。")
            return
        overwrite = messagebox.askyesno(
            "解密文件(夹)",
            "如果输出目录中已经有同名文件，是否允许覆盖？\n\n选择“否”时，系统会自动生成不重名文件。",
        )
        args = python_command(
            "vault",
            "decrypt",
            source,
            "--password",
            password,
            "--output-dir",
            output_dir,
            db_path=self.effective_db_path(),
        )
        if overwrite:
            args.append("--overwrite")
        self.start_command(CommandSpec("解密文件(夹)", args, display_args=redact_password_args(args)))

    def run_scan(self) -> None:
        if not self.validate_dir(self.input_dir.get(), "待整理目录"):
            return
        if not self.ensure_database_ready():
            return
        args = python_command(
            "scan",
            self.input_dir.get(),
            "--output",
            str(self.effective_output_dir()),
            *self.common_model_args(),
            db_path=self.effective_db_path(),
        )
        self.start_command(CommandSpec("扫描分类", args, env_overrides=self.video_strength_env()))

    def run_plan(self) -> None:
        if not self.validate_dir(self.input_dir.get(), "待整理目录"):
            return
        if not self.ensure_database_ready():
            return
        args = python_command(
            "plan",
            self.input_dir.get(),
            "--output",
            str(self.effective_output_dir()),
            "--classified-output",
            self.classified_dir.get(),
            "--min-confidence",
            str(self.min_confidence.get()),
            *self.common_model_args(),
            db_path=self.effective_db_path(),
        )
        self.start_command(CommandSpec("生成整理计划", args, long_running=True, env_overrides=self.video_strength_env()), after_success=self.fill_latest_plan)

    def staging_dir_path(self) -> Path:
        return Path(self.classified_dir.get()) / STAGING_DIR

    def open_staging_dir(self) -> None:
        self.open_path(self.staging_dir_path())

    def publish_staging_dir(self) -> None:
        staging_dir = self.staging_dir_path()
        if not staging_dir.exists() or not staging_dir.is_dir():
            messagebox.showwarning("确认暂存区", f"暂存区不存在：\n{staging_dir}\n\n请先勾选“先放暂存区”并应用整理计划。")
            return
        if not any(staging_dir.iterdir()):
            messagebox.showwarning("确认暂存区", f"暂存区为空：\n{staging_dir}")
            return
        confirmed = messagebox.askyesno(
            "确认暂存区",
            "将把你手动调整后的暂存区发布为正式分类目录。\n\n"
            "系统会先把当前正式分类目录中的旧内容移动到 _旧分类备份_时间戳，再把 _暂存区 的内容移动到正式分类目录。\n\n"
            "这个操作不会重新读取 sort_plan.jsonl，而是以你当前调整后的暂存区文件夹结构为准。是否继续？",
        )
        if not confirmed:
            return
        try:
            feedback_count = self.record_staging_feedback(staging_dir)
            report = publish_staging_area(self.classified_dir.get(), backup_existing=True, overwrite=False)
        except Exception as exc:
            messagebox.showerror("确认暂存区失败", str(exc))
            return
        self.log(
            "暂存区已发布为正式分类目录。\n"
            f"已记录暂存区用户偏好：{feedback_count} 条。\n"
            f"发布条目：{report.get('published_count')}，备份旧内容：{report.get('backup_count')}，"
            f"备份目录：{report.get('backup_root') or '无'}\n"
            f"发布报告：{Path(self.classified_dir.get()) / 'staging_publish_report.jsonl'}\n"
        )
        messagebox.showinfo("确认暂存区", f"暂存区已发布完成，旧分类内容已备份。\n已记录用户偏好：{feedback_count} 条。")

    def record_staging_feedback(self, staging_dir: Path) -> int:
        if not self.plan_path.get().strip():
            self.fill_latest_plan(silent=True)
        if not self.plan_path.get().strip():
            return 0

        plan_entries = load_sort_plan(self.plan_path.get())
        entries_by_hash = {str(entry.get("source_hash") or ""): entry for entry in plan_entries if entry.get("source_hash")}
        if not entries_by_hash:
            return 0

        conn = connect_db(self.effective_db_path())
        init_db(conn)
        saved = 0
        try:
            for staged_file in staging_dir.rglob("*"):
                if not staged_file.is_file():
                    continue
                try:
                    source_hash = file_hash(staged_file)
                    entry = entries_by_hash.get(source_hash)
                except OSError:
                    continue
                if not entry:
                    continue
                try:
                    relative = staged_file.relative_to(staging_dir)
                except ValueError:
                    continue
                parts = relative.parts[:-1]
                if not parts:
                    continue
                new_category = parts[0]
                new_subcategory = parts[1] if len(parts) >= 2 else ""
                old_category = str(entry.get("category") or "")
                old_subcategory = str(entry.get("subcategory") or "")
                if new_category == old_category and new_subcategory == old_subcategory:
                    continue
                save_user_feedback(conn, {
                    "file_path": entry.get("source_path", ""),
                    "content_hash": source_hash,
                    "old_category": old_category,
                    "old_subcategory": old_subcategory,
                    "new_category": new_category,
                    "new_subcategory": new_subcategory,
                    "new_target_path": str(Path(self.classified_dir.get()) / relative),
                    "feedback_type": "staging_drag_drop",
                    "reason": "用户在暂存区目录手动拖拽调整分类",
                })
                saved += 1
        finally:
            conn.close()
        return saved

    def run_undo(self) -> None:
        if not self.ensure_database_ready():
            return
        report_path = self.effective_output_dir() / "apply_report.jsonl"
        if not report_path.exists():
            chosen = filedialog.askopenfilename(
                title="选择要回滚的 apply_report.jsonl",
                filetypes=[("Apply report", "apply_report.jsonl"), ("JSONL", "*.jsonl"), ("All files", "*.*")],
            )
            if not chosen:
                return
            report_path = Path(chosen)
        confirmed = messagebox.askyesno(
            "确认回滚",
            "回滚会读取 apply_report.jsonl：\n"
            f"{report_path}\n\n"
            "如果当时是复制整理，回滚会删除复制到分类目录里的文件；如果当时是移动整理，回滚会把文件移回原路径。是否继续？",
        )
        if not confirmed:
            return
        args = python_command("undo", str(report_path), "--report-dir", str(self.effective_output_dir()), db_path=self.effective_db_path())
        self.start_command(CommandSpec("回滚上次应用", args))

    def run_apply(self) -> None:
        if not self.ensure_database_ready():
            return
        if not self.plan_path.get().strip():
            self.fill_latest_plan(silent=True)
        if not self.plan_path.get().strip():
            messagebox.showwarning("整理计划文件", "没有找到整理计划，请先生成整理计划，或者手动选择 sort_plan.jsonl。")
            return
        if self.move_files.get():
            confirm = messagebox.askyesno("确认移动原文件", "你选择了移动原文件。建议先使用复制或暂存区确认结果。确定继续吗？")
            if not confirm:
                return
        report_dir = self.diagnostic_report_dir() if self.diagnostic_reports.get() else self.effective_output_dir()
        args = python_command("apply", self.plan_path.get(), "--report-dir", str(report_dir), db_path=self.effective_db_path())
        if self.staging.get():
            args.append("--staging")
        if self.move_files.get():
            args.append("--move")
        self.start_command(CommandSpec("应用整理计划", args))

    def scheduled_job_args(self) -> list[str] | None:
        job_action = self.schedule_job_action.get()
        args = python_command(
            "queue",
            "add",
            "--job-action",
            job_action,
            "--output",
            str(self.effective_output_dir()),
            "--classified-output",
            self.classified_dir.get(),
            "--root",
            self.input_dir.get(),
            "--index-dir",
            str(self.effective_output_dir()),
            "--min-confidence",
            str(self.min_confidence.get()),
            "--priority",
            str(self.schedule_priority.get()),
            "--ocr-engine",
            self.ocr_engine.get(),
            "--video-analysis",
            self.video_mode.get(),
            db_path=self.effective_db_path(),
        )
        run_at = self.schedule_run_at.get().strip()
        if run_at:
            args.extend(["--run-at", run_at])
        interval = float(self.schedule_interval_minutes.get())
        if interval > 0:
            args.extend(["--interval-minutes", str(interval)])
        if self.no_llm.get():
            args.append("--no-llm")
        if self.diagnostic_reports.get() or job_action == "audit-report":
            args.append("--diagnostic-reports")
        if self.extract_archives.get():
            args.append("--extract-archives")
        if self.staging.get():
            args.append("--staging")
        if self.move_files.get():
            args.append("--move")
        if job_action == "apply-plan":
            if not self.plan_path.get().strip():
                self.fill_latest_plan(silent=True)
            if not self.plan_path.get().strip():
                messagebox.showwarning("定时任务", "apply-plan 需要先选择或生成 sort_plan.jsonl。")
                return None
            args.extend(["--plan-path", self.plan_path.get()])
        return args

    def add_scheduled_job(self) -> None:
        if not self.ensure_database_ready():
            return
        args = self.scheduled_job_args()
        if not args:
            return
        self.start_command(CommandSpec("加入定时队列", args, env_overrides=self.video_strength_env()))

    def start_scheduler(self) -> None:
        if not self.ensure_database_ready():
            return
        if self.scheduler_process and self.scheduler_process.poll() is None:
            self.log("后台调度器已经在运行。\n")
            return
        args = python_command("queue", "run", "--loop", db_path=self.effective_db_path())
        self.log(f"\n== 启动后台调度器 ==\n{format_command(args)}\n")
        env = subprocess_env()
        env.update(self.video_strength_env())
        self.scheduler_process = subprocess.Popen(
            args,
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        threading.Thread(target=self.stream_process_output, args=(self.scheduler_process, "后台调度器"), daemon=True).start()

    def stop_scheduler(self) -> None:
        if self.scheduler_process and self.scheduler_process.poll() is None:
            self.scheduler_process.terminate()
            self.log("已请求停止后台调度器。\n")
        else:
            self.log("后台调度器没有运行。\n")

    def list_queue_jobs(self) -> None:
        self.start_command(CommandSpec("查看定时队列", python_command("queue", "list", db_path=self.effective_db_path())))

    def show_queue_history(self) -> None:
        self.start_command(CommandSpec("查看定时历史", python_command("queue", "history", db_path=self.effective_db_path())))

    def build_faiss_index(self) -> None:
        if not self.ensure_database_ready():    
            return
        args = python_command("index", "build", "--index-dir", str(self.effective_output_dir()), db_path=self.effective_db_path())
        self.start_command(CommandSpec("构建 FAISS 索引", args, long_running=True))

    def show_faiss_index_status(self) -> None:
        if not self.ensure_database_ready():
            return
        args = python_command("index", "status", "--index-dir", str(self.effective_output_dir()), db_path=self.effective_db_path())
        self.start_command(CommandSpec("查看 FAISS 索引", args))

    def run_semantic_search(self) -> None:
        if not self.ensure_database_ready():
            return
        query = self.search_query.get().strip()
        if not query:
            messagebox.showwarning("语义搜索", "请先输入检索词。")
            return
        args = python_command(
            "search",
            query,
            "--limit",
            str(self.search_limit.get()),
            "--index-dir",
            str(self.effective_output_dir()),
            db_path=self.effective_db_path(),
        )
        args.append("--use-index" if self.search_use_index.get() else "--no-index")
        args.append("--rerank" if self.search_rerank.get() else "--no-rerank")
        args.append("--group-by-document" if self.search_group_docs.get() else "--no-group-by-document")
        self.start_command(CommandSpec("语义搜索", args))

    def fill_latest_plan(self, silent: bool = False) -> None:
        plan = latest_plan_file(self.effective_output_dir())
        if plan:
            self.plan_path.set(str(plan))
            self.log(f"已找到最新整理计划：{plan}\n")
            self.save_settings()
        elif not silent:
            messagebox.showinfo("整理计划", "当前结果目录下还没有找到 sort_plan.jsonl。")

    def start_workbench(self) -> None:
        if not self.ensure_database_ready():
            return
        if self.server_process and self.server_process.poll() is None:
            self.open_workbench()
            return
        host = "127.0.0.1"
        selected_port = int(self.port.get())
        available_port = next_available_port(host, selected_port)
        if available_port != selected_port:
            self.port.set(available_port)
            self.save_settings()
            self.log(f"端口 {selected_port} 已被其他服务占用，已改用 {available_port} 启动当前工作台。\n")
        args = python_command(
            "serve",
            "--host",
            host,
            "--port",
            str(available_port),
            db_path=self.effective_db_path(),
        )
        self.log(f"\n== 启动工作台 ==\n{format_command(args)}\n")
        self.server_process = subprocess.Popen(
            args,
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=subprocess_env(),
        )
        threading.Thread(target=self.stream_process_output, args=(self.server_process, "工作台"), daemon=True).start()
        self.root.after(1200, self.open_workbench)

    def open_workbench(self) -> None:
        webbrowser.open(f"http://127.0.0.1:{self.port.get()}")

    def open_path(self, path: str | Path) -> None:
        target = Path(path)
        target.mkdir(parents=True, exist_ok=True) if not target.suffix else target.parent.mkdir(parents=True, exist_ok=True)
        try:
            import os

            os.startfile(str(target))
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc))

    def start_command(self, spec: CommandSpec, after_success=None) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("任务正在运行", "当前已有任务在运行，请等待结束或点击“停止当前任务”。")
            return
        self.save_settings()
        self.log(f"\n== {spec.title} ==\n{format_command(spec.display_args or spec.args)}\n")
        self.worker = threading.Thread(target=self.run_process, args=(spec, after_success), daemon=True)
        self.worker.start()

    def run_process(self, spec: CommandSpec, after_success=None) -> None:
        try:
            env = subprocess_env()
            if spec.env_overrides:
                env.update(spec.env_overrides)
            self.process = subprocess.Popen(
                spec.args,
                cwd=str(PROJECT_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            self.stream_process_output(self.process, spec.title)
            return_code = self.process.wait()
            if return_code == 0:
                self.output_queue.put(f"== {spec.title} 完成 ==\n")
                if after_success:
                    self.root.after(0, after_success)
            else:
                self.output_queue.put(f"== {spec.title} 失败，退出码 {return_code} ==\n")
        except Exception as exc:
            self.output_queue.put(f"任务启动失败：{exc}\n")
        finally:
            self.process = None

    def stream_process_output(self, process: subprocess.Popen, title: str) -> None:
        if not process.stdout:
            return
        for line in process.stdout:
            self.output_queue.put(line)
        if title == "工作台" and process.poll() not in (None, 0):
            self.output_queue.put(f"工作台进程已退出，退出码 {process.returncode}\n")

    def stop_current_process(self) -> None:
        stopped = False
        for process in (self.process, self.server_process, self.scheduler_process):
            if process and process.poll() is None:
                process.terminate()
                stopped = True
        if stopped:
            self.log("已请求停止当前进程。\n")
        else:
            self.log("当前没有正在运行的进程。\n")

    def drain_output_queue(self) -> None:
        while True:
            try:
                item = self.output_queue.get_nowait()
            except queue.Empty:
                break
            self.log(item)
        self.root.after(150, self.drain_output_queue)

    def log(self, text: str) -> None:
        self.log_box.insert("end", clean_log_text(text))
        self.log_box.see("end")

    def save_settings(self) -> None:
        save_gui_settings({
            "input_dir": self.input_dir.get(),
            "output_dir": self.output_dir.get(),
            "classified_dir": self.classified_dir.get(),
            "db_path": self.db_path.get(),
            "plan_path": self.plan_path.get(),
            "ocr_engine": self.ocr_engine.get(),
            "video_mode": self.video_mode.get(),
            "video_strength": self.video_strength.get(),
            "port": self.port.get(),
            "min_confidence": self.min_confidence.get(),
            "no_llm": self.no_llm.get(),
            "incremental": self.incremental.get(),
            "staging": self.staging.get(),
            "move_files": self.move_files.get(),
            "diagnostic_reports": self.diagnostic_reports.get(),
            "extract_archives": self.extract_archives.get(),
            "search_query": self.search_query.get(),
            "search_limit": self.search_limit.get(),
            "search_use_index": self.search_use_index.get(),
            "search_rerank": self.search_rerank.get(),
            "search_group_docs": self.search_group_docs.get(),
            "schedule_job_action": self.schedule_job_action.get(),
            "schedule_run_at": self.schedule_run_at.get(),
            "schedule_interval_minutes": self.schedule_interval_minutes.get(),
            "schedule_priority": self.schedule_priority.get(),
        })


def format_command(args: list[str]) -> str:
    return " ".join(f'"{arg}"' if " " in str(arg) else str(arg) for arg in args)


def main() -> None:
    root = Tk()
    app = DesktopApp(root)

    def on_close() -> None:
        app.save_settings()
        running = [process for process in (app.process, app.scheduler_process) if process and process.poll() is None]
        if running:
            if not messagebox.askyesno("仍有任务运行", "当前任务或后台调度器还在运行，确定关闭窗口并停止吗？"):
                return
            app.stop_current_process()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
