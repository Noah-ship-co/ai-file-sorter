"""本地后台任务队列，用 JSON 文件实现定时任务、失败重试和调度器心跳。"""

import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable


QUEUE_PATH = Path("data") / "job_queue.json"
HISTORY_PATH = Path("data") / "job_history.jsonl"
LOCK_PATH = Path("data") / "scheduler_lock.json"
HEARTBEAT_PATH = Path("data") / "scheduler_heartbeat.json"
QUEUE_LOCK_PATH = Path("data") / "job_queue.lock"
JOB_LOG_DIR = Path("data") / "job_logs"


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_time(value: str | None) -> datetime:
    if not value:
        return datetime.now()
    return datetime.fromisoformat(value)


def load_queue(path: Path | None = None) -> list[dict]:
    path = path or QUEUE_PATH
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


@contextmanager
def queue_file_lock(timeout: float = 10.0):
    QUEUE_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()
    handle = None
    while True:
        try:
            handle = os.open(str(QUEUE_LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(handle, str(os.getpid()).encode("utf-8"))
            break
        except FileExistsError:
            if time.time() - start > timeout:
                raise TimeoutError("队列文件正被其他进程写入，等待超时")
            time.sleep(0.1)
    try:
        yield
    finally:
        if handle is not None:
            os.close(handle)
        QUEUE_LOCK_PATH.unlink(missing_ok=True)


def save_queue(jobs: list[dict], path: Path | None = None) -> None:
    path = path or QUEUE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with queue_file_lock():
        tmp.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def enqueue_job(
    action: str,
    payload: dict | None = None,
    run_at: str | None = None,
    interval_minutes: float | None = None,
    priority: int = 50,
    max_attempts: int = 3,
    retry_delay_seconds: float = 300,
) -> dict:
    jobs = load_queue()
    job = {
        "job_id": uuid.uuid4().hex[:12],
        "action": action,
        "payload": payload or {},
        "status": "queued",
        "created_at": now_iso(),
        "run_at": (parse_time(run_at) if run_at else datetime.now()).isoformat(timespec="seconds"),
        "interval_minutes": interval_minutes,
        "priority": int(priority),
        "max_attempts": max(1, int(max_attempts)),
        "attempt_count": 0,
        "retry_delay_seconds": max(0.0, float(retry_delay_seconds)),
        "next_retry_at": "",
        "last_run_at": "",
        "last_status": "",
        "last_message": "",
        "run_count": 0,
        "progress": {"current": 0, "total": 0, "message": "等待运行"},
        "cancel_requested": False,
    }
    jobs.append(job)
    save_queue(jobs)
    return job


def list_jobs() -> list[dict]:
    return sorted((normalize_job(job) for job in load_queue()), key=job_sort_key)


def normalize_job(job: dict) -> dict:
    job = dict(job)
    job.setdefault("priority", 50)
    job.setdefault("max_attempts", 3)
    job.setdefault("attempt_count", 0)
    job.setdefault("retry_delay_seconds", 300)
    job.setdefault("next_retry_at", "")
    return job


def job_sort_key(job: dict) -> tuple:
    try:
        due = parse_time(job.get("run_at"))
    except (TypeError, ValueError):
        due = datetime.now()
    return (-int(job.get("priority") or 50), due, job.get("created_at") or "")


def find_job(jobs: list[dict], job_id: str) -> dict | None:
    for job in jobs:
        if job.get("job_id") == job_id:
            return job
    return None


def update_job(job_id: str, action: str) -> dict:
    jobs = load_queue()
    job = find_job(jobs, job_id)
    if not job:
        raise ValueError(f"未找到队列任务：{job_id}")

    if action == "pause":
        job["status"] = "paused"
        job["last_message"] = "已暂停"
    elif action == "resume":
        job["status"] = "scheduled" if job.get("interval_minutes") else "queued"
        job["last_message"] = "已恢复"
    elif action == "run-now":
        job["status"] = "queued"
        job["run_at"] = datetime.now().isoformat(timespec="seconds")
        job["next_retry_at"] = ""
        job["last_message"] = "已设置为立即运行"
    elif action == "delete":
        jobs = [item for item in jobs if item.get("job_id") != job_id]
        save_queue(jobs)
        return {"job_id": job_id, "status": "deleted"}
    elif action == "cancel":
        job["cancel_requested"] = True
        job["last_message"] = "已请求取消，正在运行的任务会在下一次检查时停止"
    else:
        raise ValueError(f"未知队列操作：{action}")

    save_queue(jobs)
    return job


def run_due_jobs(executor: Callable[[dict], str], once: bool = True) -> list[dict]:
    jobs = [normalize_job(job) for job in load_queue()]
    results = []
    now = datetime.now()
    changed = False
    for job in sorted(jobs, key=job_sort_key):
        if job.get("status") not in {"queued", "scheduled"}:
            continue
        try:
            due = parse_time(job.get("run_at"))
        except ValueError:
            due = now
        if due > now:
            continue
        if job.get("cancel_requested"):
            job["status"] = "cancelled"
            job["last_status"] = "cancelled"
            job["last_message"] = "任务已取消"
            write_history(job, "cancelled")
            results.append(dict(job))
            changed = True
            continue
        job["attempt_count"] = int(job.get("attempt_count") or 0) + 1
        job["progress"] = {"current": 0, "total": 1, "message": "开始执行"}
        append_job_log(job, "开始执行")
        try:
            message = executor(job)
            job["last_status"] = "success"
            job["last_message"] = message
            status = "success"
            job["attempt_count"] = 0
            job["next_retry_at"] = ""
            job["progress"] = {"current": 1, "total": 1, "message": "执行成功"}
            append_job_log(job, f"执行成功：{message}")
        except Exception as exc:
            job["last_status"] = "failed"
            job["last_message"] = str(exc)
            status = "failed"
            job["progress"] = {"current": 0, "total": 1, "message": f"执行失败：{exc}"}
            append_job_log(job, f"执行失败：{exc}")
        job["last_run_at"] = now_iso()
        job["run_count"] = int(job.get("run_count") or 0) + 1
        interval = job.get("interval_minutes")
        if status == "failed" and int(job.get("attempt_count") or 0) < int(job.get("max_attempts") or 1):
            # 失败后不立刻死掉，而是按延迟时间重新排队，这样偶发错误还能自动恢复。
            delay = float(job.get("retry_delay_seconds") or 0)
            retry_at = datetime.now() + timedelta(seconds=delay)
            job["status"] = "queued"
            job["run_at"] = retry_at.isoformat(timespec="seconds")
            job["next_retry_at"] = job["run_at"]
        elif interval:
            # 有 interval 的任务是周期任务，成功后继续安排下一次运行。
            job["status"] = "scheduled"
            job["run_at"] = (datetime.now() + timedelta(minutes=float(interval))).isoformat(timespec="seconds")
            job["next_retry_at"] = ""
        else:
            job["status"] = "done" if status == "success" else "failed"
            job["next_retry_at"] = ""
        write_history(job, status)
        results.append(dict(job))
        changed = True
        if once:
            break
    if changed:
        save_queue(jobs)
    return results


def write_history(job: dict, status: str) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "time": now_iso(),
        "job_id": job.get("job_id"),
        "action": job.get("action"),
        "status": status,
        "message": job.get("last_message", ""),
        "attempt_count": job.get("attempt_count", 0),
        "max_attempts": job.get("max_attempts", 1),
        "next_retry_at": job.get("next_retry_at", ""),
    }
    with HISTORY_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def append_job_log(job: dict, message: str) -> None:
    JOB_LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = JOB_LOG_DIR / f"{job.get('job_id')}.log"
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{now_iso()} {message}\n")


def load_history(limit: int = 100) -> list[dict]:
    if not HISTORY_PATH.exists():
        return []
    lines = HISTORY_PATH.read_text(encoding="utf-8").splitlines()[-limit:]
    result = []
    for line in lines:
        try:
            result.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return result


def acquire_scheduler_lock(stale_seconds: float = 300) -> dict:
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    if LOCK_PATH.exists():
        try:
            existing = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}
        heartbeat_time = existing.get("heartbeat_at") or existing.get("locked_at")
        try:
            last_seen = parse_time(heartbeat_time)
        except (TypeError, ValueError):
            last_seen = now - timedelta(seconds=stale_seconds + 1)
        if (now - last_seen).total_seconds() <= stale_seconds:
            raise RuntimeError(f"调度器已在运行：pid={existing.get('pid')} locked_at={existing.get('locked_at')}")

    lock = {
        "pid": os.getpid(),
        "locked_at": now_iso(),
        "heartbeat_at": now_iso(),
        "stale_seconds": stale_seconds,
    }
    LOCK_PATH.write_text(json.dumps(lock, ensure_ascii=False, indent=2), encoding="utf-8")
    write_scheduler_heartbeat("locked")
    return lock


def write_scheduler_heartbeat(status: str = "running") -> dict:
    payload = {
        "pid": os.getpid(),
        "status": status,
        "heartbeat_at": now_iso(),
    }
    HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
    HEARTBEAT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if LOCK_PATH.exists():
        try:
            lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            lock = {}
        if lock.get("pid") == os.getpid():
            lock["heartbeat_at"] = payload["heartbeat_at"]
            LOCK_PATH.write_text(json.dumps(lock, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def release_scheduler_lock() -> None:
    if not LOCK_PATH.exists():
        write_scheduler_heartbeat("stopped")
        return
    try:
        lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        lock = {}
    if lock.get("pid") == os.getpid():
        LOCK_PATH.unlink(missing_ok=True)
    write_scheduler_heartbeat("stopped")


def scheduler_status() -> dict:
    return {
        "lock": read_json_file(LOCK_PATH),
        "heartbeat": read_json_file(HEARTBEAT_PATH),
    }


def read_json_file(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}
