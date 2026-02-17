from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Optional

from flask import (
    Flask,
    Response,
    abort,
    make_response,
    render_template,
    request,
    send_from_directory,
    stream_with_context,
)

from job_store import JobStore
from yt_service import (
    MAX_URL_LENGTH,
    download_with_ytdlp,
    ffmpeg_available,
    list_formats,
    validate_youtube_url,
)

BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_ROOT = BASE_DIR / "data" / "downloads"
DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)

JOB_ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")

app = Flask(__name__)
job_store = JobStore(str(DOWNLOAD_ROOT), max_jobs_per_hour=10, max_concurrent_jobs=2)


def get_client_ip() -> str:
    forwarded_for = request.headers.get("X-Forwarded-For", "")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.remote_addr or "unknown"


def get_param(name: str, default: str = "") -> str:
    value: Optional[Any]
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        value = payload.get(name, default)
    else:
        value = request.form.get(name, default)

    if value is None:
        return default
    return str(value).strip()


def render_progress_error(message: str, status_code: int = 400):
    html = render_template("partials/progress.html", error_message=message, job_id=None)
    return make_response(html, status_code)


def run_job_worker(job_id: str) -> None:
    job = job_store.get_job(job_id)
    if not job:
        return

    try:
        with job_store.acquire_slot(job_id):
            download_with_ytdlp(
                job_store=job_store,
                job_id=job_id,
                url=job["url"],
                mode=job["mode"],
                format_id=job["format_id"],
                job_dir=job["job_dir"],
            )
    except Exception as exc:
        job_store.push_event(
            job_id,
            status="error",
            speed="-",
            eta="-",
            msg=f"Unexpected worker error: {exc}",
        )


@app.get("/")
def index():
    return render_template("index.html", ffmpeg_ready=ffmpeg_available(), max_url_length=MAX_URL_LENGTH)


@app.post("/api/formats")
def api_formats():
    url = get_param("url")
    ffmpeg_ready = ffmpeg_available()

    if not url:
        return (
            render_template("partials/formats.html", error="Please enter a YouTube URL.", ffmpeg_ready=ffmpeg_ready),
            400,
        )

    is_valid, error_message = validate_youtube_url(url, max_length=MAX_URL_LENGTH)
    if not is_valid:
        return render_template("partials/formats.html", error=error_message, ffmpeg_ready=ffmpeg_ready), 400

    try:
        title, formats, audio_reference = list_formats(url)
    except Exception as exc:
        return (
            render_template(
                "partials/formats.html",
                error=f"Failed to fetch qualities: {exc}",
                ffmpeg_ready=ffmpeg_ready,
            ),
            400,
        )

    return render_template(
        "partials/formats.html",
        url=url,
        title=title,
        formats=formats,
        audio_reference=audio_reference,
        ffmpeg_ready=ffmpeg_ready,
    )


@app.post("/api/start")
def api_start():
    url = get_param("url")
    mode = get_param("mode")
    format_id = get_param("format_id") or None

    if not url:
        return render_progress_error("Please enter a YouTube URL.")

    is_valid, error_message = validate_youtube_url(url, max_length=MAX_URL_LENGTH)
    if not is_valid:
        return render_progress_error(error_message)

    if mode not in {"best", "format", "audio"}:
        return render_progress_error("Invalid mode. Allowed values: best, format, audio.")

    if mode == "format" and not format_id:
        return render_progress_error("Missing format_id for mode='format'.")

    if mode in {"best", "audio"} and not ffmpeg_available():
        return render_progress_error(
            "FFmpeg is not available in PATH. Install FFmpeg to use MAX Quality and Audio Only (MP3)."
        )

    client_ip = get_client_ip()
    if not job_store.allow_new_job(client_ip):
        return render_progress_error("Rate limit exceeded: maximum 10 jobs per hour per IP.", status_code=429)

    job_id = job_store.create_job(url=url, mode=mode, format_id=format_id, ip=client_ip)

    thread = threading.Thread(target=run_job_worker, args=(job_id,), daemon=True, name=f"download-{job_id[:8]}")
    thread.start()

    response = make_response(render_template("partials/progress.html", error_message=None, job_id=job_id), 202)
    response.headers["HX-Trigger"] = json.dumps({"job_started": {"job_id": job_id}})
    return response


@app.get("/api/events/<job_id>")
def api_events(job_id: str):
    if not JOB_ID_PATTERN.match(job_id):
        abort(404)

    if not job_store.get_job(job_id):
        abort(404)

    def event_stream():
        while True:
            event = job_store.next_event(job_id, timeout=1.0)

            if event is None:
                if job_store.is_done(job_id) and not job_store.has_pending_events(job_id):
                    break
                yield ": keep-alive\n\n"
                continue

            payload = json.dumps(event, ensure_ascii=True)
            yield f"data: {payload}\n\n"

            if event.get("status") in {"finished", "error"} and not job_store.has_pending_events(job_id):
                break

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }
    return Response(stream_with_context(event_stream()), headers=headers, mimetype="text/event-stream")


@app.get("/downloads/<job_id>/<filename>")
def download_file(job_id: str, filename: str):
    if not JOB_ID_PATTERN.match(job_id):
        abort(404)

    safe_name = os.path.basename(filename)
    if safe_name != filename:
        abort(404)

    job_dir = DOWNLOAD_ROOT / job_id
    if not job_dir.is_dir():
        abort(404)

    file_path = job_dir / safe_name
    if not file_path.is_file():
        abort(404)

    return send_from_directory(str(job_dir), safe_name, as_attachment=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
