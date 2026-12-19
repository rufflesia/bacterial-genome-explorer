from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.domain.models.entities import DownloadJob, DownloadStatus
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.ui.theme_helpers import theme_color


ASSET_LABELS = {
    "assembly_package": "Genome Package",
    "protein_fasta": "Protein FASTA",
    "wp_protein_and_gene": "WP_ Protein + DNA",
    "wp_protein_and_genome": "WP_ + Full Genome",
    "project_export_zip": "Project ZIP",
    "project_export_folder": "Project Folder",
}

FORMAT_SHORT = {
    "SEQUENCE_REPORT": "SeqReport",
    "GENOME_FASTA": "Genome",
    "PROT_FASTA": "Protein",
    "CDS_FASTA": "CDS",
    "RNA_FASTA": "RNA",
    "GENOME_GFF": "GFF3",
    "GENOME_GBFF": "GBFF",
}


def format_asset_type(raw: str) -> str:
    if not raw:
        return "-"
    if raw in ASSET_LABELS:
        return ASSET_LABELS[raw]
    if "," in raw:
        parts = [FORMAT_SHORT.get(p.strip(), p.strip()) for p in raw.split(",") if p.strip()]
        parts = [p for p in parts if p != "SeqReport"] or parts
        return ", ".join(parts)
    return FORMAT_SHORT.get(raw, raw)


class DownloadsPage(QWidget):
    """Two-pane, table-only Downloads registry with guaranteed readable File Location column,
    Show in Folder links, and Moved/Missing recovery."""

    downloads_updated = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._bio_jobs: List[DownloadJob] = []
        self._export_jobs: List[DownloadJob] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(8)

        hdr = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        t = QLabel("Downloads & Exports")
        t.setProperty("class", "PageTitle")
        sub = QLabel("Direct file locations for downloaded genomes, WP_ proteins, and project ZIP/folder exports.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(t)
        t_col.addWidget(sub)
        hdr.addLayout(t_col, 1)

        btn_open_root = QPushButton("Open Downloads Folder")
        btn_open_root.setProperty("class", "SecondaryBtn")
        btn_open_root.clicked.connect(lambda: reveal_in_file_manager(self.ctx.config.downloads_dir))
        btn_refresh = QPushButton("Refresh")
        btn_refresh.setProperty("class", "SecondaryBtn")
        btn_refresh.clicked.connect(self.refresh)
        hdr.addWidget(btn_open_root)
        hdr.addWidget(btn_refresh)
        root.addLayout(hdr)

        splitter = QSplitter(Qt.Vertical)

        p1 = QWidget()
        p1_lay = QVBoxLayout(p1)
        p1_lay.setContentsMargins(0, 0, 0, 0)
        p1_lay.setSpacing(4)
        p1_lbl = QLabel("Downloaded Genomes & WP_ Proteins")
        p1_lbl.setProperty("class", "SectionAccent")
        p1_lay.addWidget(p1_lbl)
        self.bio_table = self._make_table()
        p1_lay.addWidget(self.bio_table, 1)
        splitter.addWidget(p1)

        p2 = QWidget()
        p2_lay = QVBoxLayout(p2)
        p2_lay.setContentsMargins(0, 4, 0, 0)
        p2_lay.setSpacing(4)
        p2_lbl = QLabel("Project Exports (ZIP Archives & Exported Folders)")
        p2_lbl.setProperty("class", "SectionGreen")
        p2_lay.addWidget(p2_lbl)
        self.export_table = self._make_table()
        p2_lay.addWidget(self.export_table, 1)
        splitter.addWidget(p2)

        splitter.setSizes([300, 200])
        root.addWidget(splitter, 1)
        self.refresh()

    def _make_table(self) -> QTableWidget:
        tbl = QTableWidget(0, 7)
        tbl.setHorizontalHeaderLabels([
            "Item / Accession", "Type", "Engine", "Status", "Path", "File Location", "Action",
        ])
        tbl.verticalHeader().setVisible(False)
        tbl.verticalHeader().setDefaultSectionSize(28)
        tbl.setAlternatingRowColors(True)
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        tbl.setSelectionBehavior(QTableWidget.SelectRows)
        tbl.setTextElideMode(Qt.ElideMiddle)

        hdr = tbl.horizontalHeader()
        hdr.setStretchLastSection(False)
        hdr.setMinimumSectionSize(55)
        for c in range(7):
            hdr.setSectionResizeMode(c, QHeaderView.Interactive)
        hdr.setSectionResizeMode(5, QHeaderView.Stretch)

        tbl.setColumnWidth(0, 130)
        tbl.setColumnWidth(1, 135)
        tbl.setColumnWidth(2, 58)
        tbl.setColumnWidth(3, 86)
        tbl.setColumnWidth(4, 78)
        tbl.setColumnWidth(5, 360)
        tbl.setColumnWidth(6, 110)
        return tbl

    def _resolve_job_path(self, job: DownloadJob) -> tuple[Optional[Path], bool]:
        if job.destination_path:
            p = Path(job.destination_path)
            if p.exists():
                return p, True
        if job.relative_path:
            rel_candidate = Path(self.ctx.config.data_dir) / job.relative_path
            if rel_candidate.exists():
                return rel_candidate, True
        return (Path(job.destination_path) if job.destination_path else None), False

    def _populate_table(self, tbl: QTableWidget, jobs: List[DownloadJob]) -> None:
        tbl.setRowCount(len(jobs))
        theme = self.ctx.config.theme
        for i, job in enumerate(jobs):
            resolved, exists = self._resolve_job_path(job)
            acc_it = QTableWidgetItem(job.accession)
            acc_it.setToolTip(job.accession)
            tbl.setItem(i, 0, acc_it)

            type_disp = format_asset_type(job.asset_type)
            type_it = QTableWidgetItem(type_disp)
            type_it.setToolTip(job.asset_type)
            tbl.setItem(i, 1, type_it)

            tbl.setItem(i, 2, QTableWidgetItem(job.engine_used))

            st_item = QTableWidgetItem(job.status.value)
            if job.status == DownloadStatus.COMPLETED:
                st_item.setForeground(theme_color(theme, "success"))
            elif job.status == DownloadStatus.FAILED:
                st_item.setForeground(theme_color(theme, "danger"))
            tbl.setItem(i, 3, st_item)

            path_state = QTableWidgetItem("OK" if exists else "Moved")
            path_state.setForeground(theme_color(theme, "success" if exists else "warning"))
            path_state.setToolTip("File/folder exists on disk" if exists else "Moved or missing — click Locate File")
            tbl.setItem(i, 4, path_state)

            loc_str = str(resolved) if resolved else (job.error_message or "-")
            loc_item = QTableWidgetItem(loc_str)
            loc_item.setToolTip(loc_str)
            tbl.setItem(i, 5, loc_item)

            if exists and resolved is not None:
                btn = QPushButton("Show in Folder")
                btn.setProperty("class", "LinkBtn")
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(lambda _=False, p=str(resolved): reveal_in_file_manager(p))
            else:
                btn = QPushButton("Locate File...")
                btn.setProperty("class", "LinkBtn")
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(lambda _=False, j=job: self._relocate_job(j))
            tbl.setCellWidget(i, 6, btn)

    def _relocate_job(self, job: DownloadJob) -> None:
        if job.id is None:
            return
        if job.asset_type.endswith("zip") or job.destination_path.endswith(".zip"):
            chosen, _ = QFileDialog.getOpenFileName(self, f"Locate {job.accession}", self.ctx.config.data_dir)
        else:
            chosen = QFileDialog.getExistingDirectory(self, f"Locate Folder for {job.accession}", self.ctx.config.data_dir)
        if not chosen:
            return
        p = Path(chosen)
        rel = None
        try:
            rel = str(p.resolve().relative_to(Path(self.ctx.config.data_dir).resolve()))
        except Exception:
            pass
        self.ctx.repo.update_download_path(job.id, str(p), rel)
        self.ctx.repo.add_app_log("INFO", "downloads", f"Relocated '{job.accession}' to {p}", project_id=job.project_id)
        self.refresh()

    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        all_jobs = self.ctx.repo.list_downloads(pid)
        self._bio_jobs = [j for j in all_jobs if j.category != "export"]
        self._export_jobs = [j for j in all_jobs if j.category == "export"]
        self._populate_table(self.bio_table, self._bio_jobs)
        self._populate_table(self.export_table, self._export_jobs)
