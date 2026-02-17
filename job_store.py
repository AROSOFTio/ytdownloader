from __future__ import annotations

import os
import queue
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import contextmanager
from typing import Any, Deque, Dict, Optional

FINAL_STATUSES = {"finished", "error"}


class JobStore:
    def __init__(
        self,
        base_download_dir: str,
        max_jobs_per_hour: int = 10,
        max_concurrent_jobs: int = 2,
    ) -> None:
        self.base_download_dir = base_download_dir
        self.max_jobs_per_hour = max_jobs_per_hour
        self.max_concurrent_jobs = max_concurrent_jobs

        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.jobs_lock = threading.RLock()

        self.rate_lock = threading.Lock()
        self.ip_jobs: Dict[str, Deque[float]] = defaultdict(deque)

        self.semaphore = threading.Semaphore(max_concurrent_jobs)

    def allow_new_job(self, ip: str) -> bool:
        now = time.time()
        cutoff = now - 3600

        with self.rate_lock:
            window = self.ip_jobs[ip]
            while window and window[0] < cutoff:
                window.popleft()

            if len(window) >= self.max_jobs_per_hour:
                return False

            window.append(now)
            return True

    def create_job(self, url: str, mode: str, ip: str, format_id: Optional[str] = None) -> str:
        job_id = uuid.uuid4().hex
        now = time.time()
        job = {
            "job_id": job_id,
            "url": url,
            "mode": mode,
            "format_id": format_id,
            "ip": ip,
            "job_dir": os.path.join(self.base_download_dir, job_id),
            "status": "queued",
            "percent": 0.0,
            "speed": "-",
            "eta": "-",
            "filename": "",
            "msg": "Queued. Waiting for an available download slot.",
            "created_at": now,
            "updated_at": now,
            "done": False,
            "events": queue.Queue(),
        }

        with self.jobs_lock:
            self.jobs[job_id] = job

        self.push_event(
            job_id,
            status="queued",
            percent=0.0,
            speed="-",
            eta="-",
            filename="",
            msg=job["msg"],
        )
        return job_id

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.jobs_lock:
            return self.jobs.get(job_id)

    def get_job_dir(self, job_id: str) -> Optional[str]:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            return job["job_dir"] if job else None

    def push_event(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        percent: Optional[float] = None,
        speed: Optional[str] = None,
        eta: Optional[str] = None,
        filename: Optional[str] = None,
        msg: Optional[str] = None,
    ) -> None:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if not job:
                return

            if status is not None:
                job["status"] = status
            if percent is not None:
                job["percent"] = max(0.0, min(100.0, float(percent)))
            if speed is not None:
                job["speed"] = speed
            if eta is not None:
                job["eta"] = eta
            if filename is not None:
                job["filename"] = filename
            if msg is not None:
                job["msg"] = msg

            job["updated_at"] = time.time()
            if job["status"] in FINAL_STATUSES:
                job["done"] = True

            payload = {
                "status": job["status"],
                "percent": round(float(job["percent"]), 2),
                "speed": job["speed"],
                "eta": job["eta"],
                "filename": job["filename"],
                "msg": job["msg"],
            }
            job["events"].put(payload)

    def next_event(self, job_id: str, timeout: float = 1.0) -> Optional[Dict[str, Any]]:
        job = self.get_job(job_id)
        if not job:
            return None

        try:
            return job["events"].get(timeout=timeout)
        except queue.Empty:
            return None

    def is_done(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        return bool(job and job["done"])

    def has_pending_events(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if not job:
            return False
        return not job["events"].empty()

    @contextmanager
    def acquire_slot(self, job_id: str):
        self.push_event(
            job_id,
            status="queued",
            msg=f"Queued. Waiting for one of {self.max_concurrent_jobs} active download slots.",
            speed="-",
            eta="-",
        )

        self.semaphore.acquire()
        try:
            self.push_event(
                job_id,
                status="starting",
                msg="Worker slot acquired. Starting yt-dlp...",
                speed="-",
                eta="-",
            )
            yield
        finally:
            self.semaphore.release()
