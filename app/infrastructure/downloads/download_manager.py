from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
import requests

from app.core.task_manager import TaskHandle
from app.infrastructure.filesystem.atomic_io import compute_sha256, verify_sha256
from app.infrastructure.logging.logger import get_logger

logger = get_logger("download_manager")


@dataclass
class DownloadProgress:
    downloaded_bytes: int
    total_bytes: int
    speed_bps: float
    eta_seconds: Optional[float]
    percent: float


class DownloadVerificationError(RuntimeError):
    pass


class ResumableDownloader:
    """Chunked HTTP downloader with Range-header resume, exponential backoff retries,
    speed/ETA metrics, pause/cancel hooks, and atomic completion after SHA256 verification."""

    def __init__(
        self,
        timeout: int = 60,
        max_retries: int = 4,
        chunk_size: int = 128 * 1024,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.chunk_size = chunk_size
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", "BacterialGenomeExplorer/1.0 (+NCBI-client)")

    def download_file(
        self,
        url: str,
        destination: Path,
        expected_sha256: Optional[str] = None,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
        headers: Optional[dict] = None,
    ) -> tuple[Path, str]:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        part_file = destination.with_suffix(destination.suffix + ".part")

        if destination.exists() and expected_sha256 and verify_sha256(destination, expected_sha256):
            return destination, expected_sha256

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            if task_handle and task_handle.is_cancelled():
                raise InterruptedError("Download cancelled by user.")
            try:
                existing_bytes = part_file.stat().st_size if part_file.exists() else 0
                req_headers = dict(headers or {})
                if existing_bytes > 0:
                    req_headers["Range"] = f"bytes={existing_bytes}-"

                with self.session.get(url, headers=req_headers, stream=True, timeout=self.timeout) as resp:
                    if resp.status_code == 416 and existing_bytes > 0:
                        part_file.unlink(missing_ok=True)
                        existing_bytes = 0
                        continue
                    resp.raise_for_status()

                    if resp.status_code == 206:
                        mode = "ab"
                        content_len = int(resp.headers.get("Content-Length", "0") or 0)
                        total_bytes = existing_bytes + content_len
                    else:
                        mode = "wb"
                        existing_bytes = 0
                        total_bytes = int(resp.headers.get("Content-Length", "0") or 0)

                    downloaded = existing_bytes
                    start_t = time.monotonic()
                    bytes_in_session = 0

                    with open(part_file, mode) as fh:
                        for chunk in resp.iter_content(chunk_size=self.chunk_size):
                            if task_handle:
                                task_handle.wait_if_paused()
                                if task_handle.is_cancelled():
                                    raise InterruptedError("Download cancelled by user.")
                            if not chunk:
                                continue
                            fh.write(chunk)
                            downloaded += len(chunk)
                            bytes_in_session += len(chunk)

                            elapsed = max(time.monotonic() - start_t, 1e-3)
                            speed = bytes_in_session / elapsed
                            if total_bytes > 0:
                                pct = min(100.0, (downloaded / total_bytes) * 100.0)
                                eta = max(0, total_bytes - downloaded) / speed if speed > 0 else None
                            else:
                                pct = 0.0
                                eta = None
                            if on_progress:
                                on_progress(DownloadProgress(downloaded, total_bytes, speed, eta, pct))

                actual_sha = compute_sha256(part_file)
                if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
                    part_file.unlink(missing_ok=True)
                    raise DownloadVerificationError(
                        f"SHA256 mismatch for {url}: expected {expected_sha256}, got {actual_sha}. File deleted."
                    )

                os.replace(part_file, destination)
                return destination, actual_sha

            except (InterruptedError, DownloadVerificationError):
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    backoff = min(30.0, (2 ** attempt))
                    logger.warning("Download retry %d/%d for %s: %s", attempt + 1, self.max_retries, url, exc)
                    time.sleep(backoff)
                else:
                    break

        raise RuntimeError(f"Download failed after {self.max_retries + 1} attempts for {url}: {last_exc}")
