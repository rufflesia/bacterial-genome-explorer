from __future__ import annotations

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
from app.core.application import ApplicationContext
from app.core.task_manager import TaskHandle
from app.domain.models.entities import DownloadEngineMode


class DownloadsPage(QWidget):
    downloads_updated = Signal()
    _progress_signal = Signal(float, str)

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._handle: TaskHandle | None = None
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        t = QLabel("Genome Downloads")
        t.setProperty("class", "PageTitle")
        top.addWidget(t)
        top.addStretch()
        top.addWidget(QLabel("Engine:"))
        self.combo = QComboBox()
        self.combo.addItems(["Automatic", "NCBI Datasets CLI", "NCBI API"])
        idx_map = {DownloadEngineMode.AUTOMATIC: 0, DownloadEngineMode.CLI: 1, DownloadEngineMode.API: 2}
        self.combo.setCurrentIndex(idx_map.get(ctx.config.download_engine, 0))
        self.combo.currentIndexChanged.connect(self._engine_changed)
        top.addWidget(self.combo)
        layout.addLayout(top)

        ctl = QHBoxLayout()
        for label, cb in [("Start", self._start), ("Pause", self._pause), ("Resume", self._resume), ("Cancel", self._cancel), ("Refresh", self.refresh)]:
            b = QPushButton(label)
            b.clicked.connect(cb)
            ctl.addWidget(b)
        ctl.addStretch()
        layout.addLayout(ctl)

        self.status_lbl = QLabel("Ready")
        self.status_lbl.setProperty("class", "MutedText")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        layout.addWidget(self.status_lbl)
        layout.addWidget(self.progress)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Accession", "Asset", "Engine", "Status", "SHA256", "Error"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)

        self._progress_signal.connect(self._on_progress_ui, Qt.ConnectionType.QueuedConnection)
        self.refresh()

    @Slot(float, str)
    def _on_progress_ui(self, pct: float, msg: str) -> None:
        self.progress.setValue(int(pct))
        if msg:
            self.status_lbl.setText(msg)

    def _engine_changed(self, i: int) -> None:
        self.ctx.config.download_engine = [DownloadEngineMode.AUTOMATIC, DownloadEngineMode.CLI, DownloadEngineMode.API][i]
        self.ctx.config_manager.save(self.ctx.config)

    def _start(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        self.progress.setValue(0)
        self.status_lbl.setText("Starting downloads...")

        def worker_fn(h: TaskHandle, rp):
            def bridged_prog(pct: float, msg: str = ""):
                rp(pct, msg)
                self._progress_signal.emit(float(pct), str(msg))
            return self.ctx.workflow_service.download_project_assemblies(
                pid, incremental=True, task_handle=h, on_progress=bridged_prog
            )

        self._handle = self.ctx.task_manager.submit(
            f"Download project #{pid}",
            worker_fn,
            category="download",
            on_done=lambda _: self.downloads_updated.emit(),
        )

    def _pause(self) -> None:
        if self._handle:
            self.ctx.task_manager.pause(self._handle.task_id)

    def _resume(self) -> None:
        if self._handle:
            self.ctx.task_manager.resume(self._handle.task_id)

    def _cancel(self) -> None:
        if self._handle:
            self.ctx.task_manager.cancel(self._handle.task_id)

    def refresh(self) -> None:
        jobs = self.ctx.repo.list_downloads(self.ctx.project_service.active_project_id)
        self.table.setRowCount(len(jobs))
        for i, j in enumerate(jobs):
            for col, v in enumerate([j.accession, j.asset_type, j.engine_used, j.status.value, (j.checksum_actual or "")[:16], j.error_message or ""]):
                self.table.setItem(i, col, QTableWidgetItem(v))
