from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.core.task_manager import TaskHandle
from app.domain.models.entities import DownloadEngineMode, DownloadStatus
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager


class DownloadsPage(QWidget):
    downloads_updated = Signal()
    _progress_signal = Signal(float, str)

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._handle: TaskHandle | None = None
        self._jobs_cache = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        top = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        t = QLabel("Downloads")
        t.setProperty("class", "PageTitle")
        sub = QLabel("Track genome packages and downloaded WP_ protein / coding DNA files.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(t)
        t_col.addWidget(sub)
        top.addLayout(t_col, 1)

        top.addWidget(QLabel("Engine:"))
        self.combo = QComboBox()
        self.combo.addItems(["Automatic", "NCBI Datasets CLI", "NCBI API"])
        idx_map = {DownloadEngineMode.AUTOMATIC: 0, DownloadEngineMode.CLI: 1, DownloadEngineMode.API: 2}
        self.combo.setCurrentIndex(idx_map.get(ctx.config.download_engine, 0))
        self.combo.currentIndexChanged.connect(self._engine_changed)
        top.addWidget(self.combo)
        layout.addLayout(top)

        ctl = QHBoxLayout()
        ctl.setSpacing(6)
        btn_start = QPushButton("Download Pending")
        btn_pause = QPushButton("Pause")
        btn_pause.setProperty("class", "SecondaryBtn")
        btn_resume = QPushButton("Resume")
        btn_resume.setProperty("class", "SecondaryBtn")
        btn_cancel = QPushButton("Cancel")
        btn_cancel.setProperty("class", "DangerBtn")
        btn_refresh = QPushButton("Refresh")
        btn_refresh.setProperty("class", "SecondaryBtn")

        btn_show_sel = QPushButton("Show Selected in Folder")
        btn_show_sel.setProperty("class", "SecondaryBtn")
        btn_open_root = QPushButton("Open Downloads Folder")
        btn_open_root.setProperty("class", "SecondaryBtn")

        btn_start.clicked.connect(self._start)
        btn_pause.clicked.connect(self._pause)
        btn_resume.clicked.connect(self._resume)
        btn_cancel.clicked.connect(self._cancel)
        btn_refresh.clicked.connect(self.refresh)
        btn_show_sel.clicked.connect(self._open_selected_folder)
        btn_open_root.clicked.connect(lambda: self._open_path(self.ctx.config.downloads_dir))

        for b in (btn_start, btn_pause, btn_resume, btn_cancel, btn_refresh):
            ctl.addWidget(b)
        ctl.addStretch()
        ctl.addWidget(btn_show_sel)
        ctl.addWidget(btn_open_root)
        layout.addLayout(ctl)

        prog_row = QHBoxLayout()
        self.status_lbl = QLabel("Ready — double-click any row or click 'Show in Folder' to open files.")
        self.status_lbl.setProperty("class", "MutedText")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(200)
        self.progress.setVisible(False)
        prog_row.addWidget(self.status_lbl, 1)
        prog_row.addWidget(self.progress)
        layout.addLayout(prog_row)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([
            "Accession", "Asset Type", "Engine", "Status", "Folder / File", "Folder Link", "Error",
        ])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)
        layout.addWidget(self.table, 1)

        self._progress_signal.connect(self._on_progress_ui, Qt.ConnectionType.QueuedConnection)
        self.refresh()

    @Slot(float, str)
    def _on_progress_ui(self, pct: float, msg: str) -> None:
        self.progress.setVisible(True)
        self.progress.setValue(int(pct))
        if msg:
            self.status_lbl.setText(msg)
        if pct >= 100.0:
            self.progress.setVisible(False)

    def _engine_changed(self, i: int) -> None:
        self.ctx.config.download_engine = [DownloadEngineMode.AUTOMATIC, DownloadEngineMode.CLI, DownloadEngineMode.API][i]
        self.ctx.config_manager.save(self.ctx.config)

    def _start(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        self.progress.setVisible(True)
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

    def _open_path(self, dest: str) -> None:
        if not dest:
            QMessageBox.information(self, "Folder Unavailable", "No local file path recorded for this item.")
            return
        ok = reveal_in_file_manager(dest)
        if not ok:
            QMessageBox.warning(self, "Folder Not Found", f"Path does not exist on disk yet:\n{dest}")

    def _open_selected_folder(self) -> None:
        r = self.table.currentRow()
        if r < 0 or r >= len(self._jobs_cache):
            self._open_path(self.ctx.config.downloads_dir)
            return
        self._open_path(self._jobs_cache[r].destination_path)

    def _on_row_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._jobs_cache):
            self._open_path(self._jobs_cache[row].destination_path)

    def refresh(self) -> None:
        jobs = self.ctx.repo.list_downloads(self.ctx.project_service.active_project_id)
        self._jobs_cache = jobs
        self.table.setRowCount(len(jobs))
        for i, j in enumerate(jobs):
            self.table.setItem(i, 0, QTableWidgetItem(j.accession))
            self.table.setItem(i, 1, QTableWidgetItem(j.asset_type))
            self.table.setItem(i, 2, QTableWidgetItem(j.engine_used))

            st_item = QTableWidgetItem(j.status.value)
            if j.status == DownloadStatus.COMPLETED:
                st_item.setForeground(QColor("#34D399"))
            elif j.status == DownloadStatus.FAILED:
                st_item.setForeground(QColor("#F87171"))
            self.table.setItem(i, 3, st_item)

            path_item = QTableWidgetItem(j.destination_path or "-")
            path_item.setToolTip(j.destination_path or "")
            self.table.setItem(i, 4, path_item)

            btn_link = QPushButton("Show in Folder")
            btn_link.setProperty("class", "LinkBtn")
            btn_link.setCursor(Qt.PointingHandCursor)
            dest = j.destination_path
            btn_link.setEnabled(bool(dest and (Path(dest).exists() or Path(dest).parent.exists())))
            btn_link.clicked.connect(lambda _=False, p=dest: self._open_path(p))
            self.table.setCellWidget(i, 5, btn_link)

            self.table.setItem(i, 6, QTableWidgetItem(j.error_message or ""))
