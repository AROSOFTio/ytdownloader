from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

if TYPE_CHECKING:
    from job_store import JobStore

MAX_URL_LENGTH = 500


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def validate_youtube_url(url: str, max_length: int = MAX_URL_LENGTH) -> Tuple[bool, str]:
    if not url:
        return False, "URL is required."

    if len(url) > max_length:
        return False, f"URL is too long. Maximum length is {max_length} characters."

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False, "URL must start with http:// or https://."

    hostname = (parsed.hostname or "").lower().strip()
    if not hostname:
        return False, "URL hostname is missing."

    is_youtube = hostname == "youtube.com" or hostname.endswith(".youtube.com")
    is_short = hostname == "youtu.be" or hostname.endswith(".youtu.be")
    if not (is_youtube or is_short):
        return False, "Only youtube.com and youtu.be links are allowed."

    return True, ""


def human_bytes(num_bytes: Optional[float]) -> str:
    if num_bytes is None:
        return "Unknown"

    value = float(num_bytes)
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while value >= 1024 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1

    if idx == 0:
        return f"{int(value)} {units[idx]}"
    return f"{value:.2f} {units[idx]}"


def human_speed(speed_bytes_per_sec: Optional[float]) -> str:
    if speed_bytes_per_sec is None:
        return "-"
    return f"{human_bytes(speed_bytes_per_sec)}/s"


def human_eta(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-"

    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return "-"

    if total < 0:
        return "-"

    minutes, secs = divmod(total, 60)
    hours, mins = divmod(minutes, 60)

    if hours > 0:
        return f"{hours}h {mins}m {secs}s"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{secs}s"


def _pick_extracted_info(info: Dict[str, Any]) -> Dict[str, Any]:
    entries = info.get("entries")
    if entries:
        for entry in entries:
            if entry:
                return entry
    return info


def _display_fps(value: Any) -> str:
    if value in (None, ""):
        return "-"

    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return str(value)

    if numeric.is_integer():
        return str(int(numeric))
    return f"{numeric:.2f}".rstrip("0").rstrip(".")


def _fps_sort_value(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def list_formats(url: str) -> Tuple[str, List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "extract_flat": False,
    }

    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    info = _pick_extracted_info(info)
    if not isinstance(info, dict):
        raise ValueError("Unable to read metadata from this URL.")

    title = info.get("title") or "Untitled video"
    rows: List[Dict[str, Any]] = []

    for fmt in info.get("formats", []):
        if fmt.get("vcodec") == "none":
            continue

        height = fmt.get("height")
        if not height:
            continue

        format_id = str(fmt.get("format_id") or "").strip()
        if not format_id:
            continue

        size = fmt.get("filesize") or fmt.get("filesize_approx")
        fps = fmt.get("fps")

        rows.append(
            {
                "height": int(height),
                "ext": fmt.get("ext") or "-",
                "fps": _display_fps(fps),
                "filesize": size,
                "filesize_human": human_bytes(size),
                "format_id": format_id,
                "_fps_sort": _fps_sort_value(fps),
                "_size_sort": int(size) if isinstance(size, (int, float)) else 0,
            }
        )

    rows.sort(key=lambda item: (item["height"], item["_fps_sort"], item["_size_sort"]), reverse=True)

    for item in rows:
        item.pop("_fps_sort", None)
        item.pop("_size_sort", None)

    audio_candidates = [
        fmt
        for fmt in info.get("formats", [])
        if fmt.get("vcodec") == "none" and fmt.get("acodec") not in (None, "none")
    ]

    audio_reference = None
    if audio_candidates:
        best_audio = max(
            audio_candidates,
            key=lambda item: (
                float(item.get("abr") or 0),
                int(item.get("filesize") or item.get("filesize_approx") or 0),
            ),
        )
        size = best_audio.get("filesize") or best_audio.get("filesize_approx")
        audio_reference = {
            "label": "Audio best",
            "ext": best_audio.get("ext") or "-",
            "fps": "-",
            "filesize_human": human_bytes(size),
            "format_id": str(best_audio.get("format_id") or "-"),
        }

    return title, rows, audio_reference


def _find_final_file(job_dir: str) -> Optional[str]:
    if not os.path.isdir(job_dir):
        return None

    ignored_suffixes = (".part", ".ytdl", ".tmp", ".temp")
    candidates: List[Tuple[float, str]] = []

    for name in os.listdir(job_dir):
        file_path = os.path.join(job_dir, name)
        if not os.path.isfile(file_path):
            continue
        if name.endswith(ignored_suffixes):
            continue
        candidates.append((os.path.getmtime(file_path), name))

    if not candidates:
        return None

    candidates.sort(reverse=True)
    return candidates[0][1]


def download_with_ytdlp(
    job_store: "JobStore",
    job_id: str,
    url: str,
    mode: str,
    format_id: Optional[str],
    job_dir: str,
) -> None:
    os.makedirs(job_dir, exist_ok=True)

    def progress_hook(event: Dict[str, Any]) -> None:
        status = event.get("status")

        if status == "downloading":
            total = event.get("total_bytes") or event.get("total_bytes_estimate")
            downloaded = event.get("downloaded_bytes") or 0
            percent = None
            if isinstance(total, (int, float)) and total > 0:
                percent = (float(downloaded) * 100.0) / float(total)

            payload: Dict[str, Any] = {
                "status": "downloading",
                "speed": human_speed(event.get("speed")),
                "eta": human_eta(event.get("eta")),
                "filename": os.path.basename(event.get("filename") or ""),
                "msg": "Downloading...",
            }
            if percent is not None:
                payload["percent"] = percent

            job_store.push_event(job_id, **payload)

        elif status == "finished":
            job_store.push_event(
                job_id,
                status="processing",
                percent=100.0,
                speed="-",
                eta="-",
                filename=os.path.basename(event.get("filename") or ""),
                msg="Download completed. Finalizing output...",
            )

    ydl_opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "restrictfilenames": True,
        "windowsfilenames": True,
        "overwrites": False,
        "outtmpl": os.path.join(job_dir, "%(title).120B-%(id)s.%(ext)s"),
        "progress_hooks": [progress_hook],
    }

    if mode == "best":
        ydl_opts["format"] = "bv*+ba/b"
        ydl_opts["merge_output_format"] = "mp4"
    elif mode == "format":
        if not format_id:
            raise ValueError("format_id is required for mode='format'.")
        ydl_opts["format"] = format_id
    elif mode == "audio":
        ydl_opts["format"] = "bestaudio/best"
        ydl_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "0",
            }
        ]
    else:
        raise ValueError("Invalid download mode.")

    job_store.push_event(
        job_id,
        status="starting",
        percent=0.0,
        speed="-",
        eta="-",
        filename="",
        msg="yt-dlp is preparing the download...",
    )

    try:
        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        final_name = _find_final_file(job_dir)
        if not final_name:
            raise RuntimeError("Download completed but no final output file was found.")

        job_store.push_event(
            job_id,
            status="finished",
            percent=100.0,
            speed="-",
            eta="0s",
            filename=final_name,
            msg="Download finished successfully.",
        )

    except DownloadError as exc:
        message = str(exc).strip() or "yt-dlp failed to download this URL."
        if "ffmpeg" in message.lower():
            message = "FFmpeg is required for this operation but was not found."

        job_store.push_event(
            job_id,
            status="error",
            speed="-",
            eta="-",
            msg=message,
        )

    except Exception as exc:
        job_store.push_event(
            job_id,
            status="error",
            speed="-",
            eta="-",
            msg=f"Download failed: {exc}",
        )
