from __future__ import annotations

import os
import ssl
import time
import urllib.request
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


def safe_replace_file(src: Path, dst: Path, retries: int = 8, delay: float = 0.25) -> None:
    """Windows-resilient atomic replace that tolerates transient antivirus/Defender file locks."""
    last_err: Optional[OSError] = None
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_err = exc
            time.sleep(delay * (attempt + 1))
    if last_err:
        raise last_err


class ResumableDownloader:
    """Chunked HTTP downloader with Range-header resume, throttled progress reporting,
    exponential backoff retries, native OS TLS trust-store fallback, pause/cancel hooks,
    and atomic completion after SHA256 verification."""

    def __init__(
        self,
        timeout: int = 60,
        max_retries: int = 3,
        chunk_size: int = 256 * 1024,
        progress_interval: float = 0.15,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.chunk_size = chunk_size
        self.progress_interval = progress_interval
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", "BacterialGenomeExplorer/1.0 (+NCBI-client)")

    def _emit_throttled(
        self,
        on_progress: Optional[Callable[[DownloadProgress], None]],
        last_emit: float,
        downloaded: int,
        total_bytes: int,
        bytes_in_session: int,
        start_t: float,
        force: bool = False,
    ) -> float:
        if not on_progress:
            return last_emit
        now = time.monotonic()
        if not force and (now - last_emit) < self.progress_interval:
            return last_emit
        elapsed = max(now - start_t, 1e-3)
        speed = bytes_in_session / elapsed
        if total_bytes > 0:
            pct = min(100.0, (downloaded / total_bytes) * 100.0)
            eta = max(0, total_bytes - downloaded) / speed if speed > 0 else None
        else:
            pct = 0.0
            eta = None
        on_progress(DownloadProgress(downloaded, total_bytes, speed, eta, pct))
        return now

    def _download_via_urllib_system_certs(
        self,
        url: str,
        part_file: Path,
        req_headers: dict,
        existing_bytes: int,
        task_handle: Optional[TaskHandle],
        on_progress: Optional[Callable[[DownloadProgress], None]],
    ) -> None:
        ctx = ssl.create_default_context()
        headers = {"User-Agent": "BacterialGenomeExplorer/1.0 (+NCBI-client)", **req_headers}
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
            status = getattr(resp, "status", 200)
            if status == 206:
                mode = "ab"
                content_len = int(resp.headers.get("Content-Length", "0") or 0)
                total_bytes = existing_bytes + content_len
            else:
                mode = "wb"
                existing_bytes = 0
                total_bytes = int(resp.headers.get("Content-Length", "0") or 0)

            downloaded = existing_bytes
            start_t = time.monotonic()
            last_emit = 0.0
            bytes_in_session = 0
            with open(part_file, mode) as fh:
                while True:
                    if task_handle:
                        task_handle.wait_if_paused()
                        if task_handle.is_cancelled():
                            raise InterruptedError("Download cancelled by user.")
                    chunk = resp.read(self.chunk_size)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    bytes_in_session += len(chunk)
                    last_emit = self._emit_throttled(
                        on_progress, last_emit, downloaded, total_bytes, bytes_in_session, start_t
                    )
            self._emit_throttled(
                on_progress, last_emit, downloaded, total_bytes, bytes_in_session, start_t, force=True
            )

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
        use_system_ssl = False
        req_timeout = (min(15, self.timeout), self.timeout)

        for attempt in range(self.max_retries + 1):
            if task_handle and task_handle.is_cancelled():
                raise InterruptedError("Download cancelled by user.")
            try:
                existing_bytes = part_file.stat().st_size if part_file.exists() else 0
                req_headers = dict(headers or {})
                if existing_bytes > 0:
                    req_headers["Range"] = f"bytes={existing_bytes}-"

                if use_system_ssl:
                    self._download_via_urllib_system_certs(
                        url, part_file, req_headers, existing_bytes, task_handle, on_progress
                    )
                else:
                    try:
                        with self.session.get(url, headers=req_headers, stream=True, timeout=req_timeout) as resp:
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
                            last_emit = 0.0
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
                                    last_emit = self._emit_throttled(
                                        on_progress, last_emit, downloaded, total_bytes, bytes_in_session, start_t
                                    )
                            self._emit_throttled(
                                on_progress, last_emit, downloaded, total_bytes, bytes_in_session, start_t, force=True
                            )
                    except requests.exceptions.SSLError as ssl_exc:
                        logger.warning("SSL error with bundled CA (%s); switching to native OS trust store.", ssl_exc)
                        use_system_ssl = True
                        self._download_via_urllib_system_certs(
                            url, part_file, req_headers, existing_bytes, task_handle, on_progress
                        )

                actual_sha = compute_sha256(part_file)
                if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
                    part_file.unlink(missing_ok=True)
                    raise DownloadVerificationError(
                        f"SHA256 mismatch for {url}: expected {expected_sha256}, got {actual_sha}. File deleted."
                    )

                safe_replace_file(part_file, destination)
                return destination, actual_sha

            except (InterruptedError, DownloadVerificationError):
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    backoff = min(10.0, float(2 ** attempt))
                    logger.warning("Download retry %d/%d for %s: %s", attempt + 1, self.max_retries, url, exc)
                    time.sleep(backoff)
                else:
                    break

        raise RuntimeError(f"Download failed for {url}: {last_exc}")
