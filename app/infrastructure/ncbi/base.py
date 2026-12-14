from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from app.core.task_manager import TaskHandle
from app.infrastructure.downloads.download_manager import DownloadProgress


class NCBIDownloadEngine(ABC):
    engine_name: str = "base"

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def download_assembly(
        self, accession: str, dest_dir: Path, include_rna: bool = True,
        include_gff3: bool = True, include_gbff: bool = True,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Dict[str, Path]: ...

    @abstractmethod
    def download_proteins(
        self, accession: str, dest_dir: Path,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Path: ...

    @abstractmethod
    def download_cds(
        self, accession: str, dest_dir: Path,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Path: ...

    @abstractmethod
    def download_metadata(self, accession: str, dest_dir: Optional[Path] = None) -> Dict[str, Any]: ...
