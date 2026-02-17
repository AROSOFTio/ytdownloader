# yt-web-downloader

Production-ready Flask app for downloading videos from YouTube links (intended for your own channel content) using `yt-dlp` and `ffmpeg`.

## Features

- Paste a YouTube URL and fetch available video qualities.
- Quality table sorted by height descending (2160p to 240p when available).
- Download modes:
  - `format`: specific `format_id`
  - `best`: `bv*+ba/b` (best video + best audio)
  - `audio`: extract MP3 from best audio
- Live progress via Server-Sent Events (status, percent, speed, ETA, filename).
- Background job processing with queueing and max 2 concurrent downloads.
- Basic per-IP rate limit: 10 jobs per hour.
- Secure output handling under `./data/downloads/<job_id>/` only.

## Tech Stack

- Python 3.10+
- Flask
- yt-dlp Python API
- FFmpeg (required for merge and MP3 extraction)
- TailwindCSS CDN
- HTMX CDN
- EventSource (SSE)

## Project Structure

```text
.
|-- app.py
|-- job_store.py
|-- yt_service.py
|-- requirements.txt
|-- README.md
|-- .gitignore
|-- static/
|   `-- app.js
|-- templates/
|   |-- index.html
|   `-- partials/
|       |-- formats.html
|       `-- progress.html
`-- data/
    `-- downloads/
```

## Setup and Run (Local)

```bash
python -m venv .venv
pip install -r requirements.txt
flask --app app run --host 0.0.0.0 --port 8000
```

Then open `http://localhost:8000`.

## Production Run (Gunicorn)

```bash
gunicorn -w 2 -b 0.0.0.0:8000 app:app
```

## FFmpeg Installation

Ubuntu/Debian:

```bash
sudo apt update
sudo apt install -y ffmpeg
```

If FFmpeg is missing, the UI shows a clear warning and disables `MAX Quality` and `Audio Only (MP3)` actions.

## API Routes

- `GET /` UI page
- `POST /api/formats` form body: `{url}` -> HTML partial of formats
- `POST /api/start` form body: `{url, mode, format_id?}` -> progress HTML partial + job id in `HX-Trigger`
- `GET /api/events/<job_id>` SSE stream of JSON events
- `GET /downloads/<job_id>/<filename>` serve completed file

## Security and Limits

- Accepts only `youtube.com` and `youtu.be` hostnames.
- URL length limited to 500 chars.
- In-memory rate limit: max 10 jobs/hour per IP.
- Safe filenames enforced with yt-dlp restricted filename options.
- User cannot choose output paths.
- Download links are constrained to files inside the job folder.

## Notes

- Job state is in-memory. If the app restarts, in-flight progress state is lost.
- Completed files remain under `data/downloads/`.
