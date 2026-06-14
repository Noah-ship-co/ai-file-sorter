from pathlib import Path

import job_queue


def isolate_queue(monkeypatch, tmp_path):
    monkeypatch.setattr(job_queue, "QUEUE_PATH", tmp_path / "queue.json")
    monkeypatch.setattr(job_queue, "HISTORY_PATH", tmp_path / "history.jsonl")
    monkeypatch.setattr(job_queue, "LOCK_PATH", tmp_path / "scheduler_lock.json")
    monkeypatch.setattr(job_queue, "HEARTBEAT_PATH", tmp_path / "heartbeat.json")
    monkeypatch.setattr(job_queue, "QUEUE_LOCK_PATH", tmp_path / "queue.lock")
    monkeypatch.setattr(job_queue, "JOB_LOG_DIR", tmp_path / "job_logs")


def test_queue_run_success_writes_history_and_log(monkeypatch, tmp_path):
    isolate_queue(monkeypatch, tmp_path)
    job = job_queue.enqueue_job("index-build", priority=10)

    results = job_queue.run_due_jobs(lambda item: "ok", once=True)

    assert results[0]["last_status"] == "success"
    assert (tmp_path / "history.jsonl").exists()
    assert (tmp_path / "job_logs" / f"{job['job_id']}.log").exists()


def test_queue_cancel_marks_job_cancelled(monkeypatch, tmp_path):
    isolate_queue(monkeypatch, tmp_path)
    job = job_queue.enqueue_job("index-build")
    job_queue.update_job(job["job_id"], "cancel")

    results = job_queue.run_due_jobs(lambda item: "should not run", once=True)

    assert results[0]["status"] == "cancelled"


def test_save_queue_is_atomic_json(monkeypatch, tmp_path):
    isolate_queue(monkeypatch, tmp_path)

    job_queue.save_queue([{"job_id": "a", "status": "queued"}])

    assert job_queue.load_queue() == [{"job_id": "a", "status": "queued"}]
