from __future__ import annotations

from pathlib import Path
from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.domain.models.entities import Assembly
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager


def _fmt_bytes(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0 KB"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


class ProjectShowcasePage(QWidget):
    project_updated = Signal()
    open_files_requested = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._assemblies: List[Assembly] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(10)

        # ---- Project Showcase Card ----
        showcase = QFrame()
        showcase.setProperty("class", "Card")
        sc = QVBoxLayout(showcase)
        sc.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.lbl_name = QLabel("Project Name")
        self.lbl_name.setProperty("class", "PageTitle")
        self.lbl_version = QLabel("v1")
        self.lbl_version.setProperty("class", "BadgePill")
        btn_backup = QPushButton("Backup DB")
        btn_backup.setProperty("class", "SecondaryBtn")
        btn_backup.clicked.connect(self._backup_db)
        btn_open_files = QPushButton("Go to Files →")
        btn_open_files.clicked.connect(self.open_files_requested.emit)
        hdr.addWidget(self.lbl_name)
        hdr.addWidget(self.lbl_version)
        hdr.addStretch()
        hdr.addWidget(btn_backup)
        hdr.addWidget(btn_open_files)
        sc.addLayout(hdr)

        # 4 uniform aligned MiniStatCards
        stats_row = QHBoxLayout()
        stats_row.setSpacing(8)
        self.lbl_creator = self._make_stat_card(stats_row, "Created By")
        self.lbl_created = self._make_stat_card(stats_row, "Created On")
        self.lbl_size = self._make_stat_card(stats_row, "Disk Size")
        self.lbl_counts = self._make_stat_card(stats_row, "Indexed Assets")
        sc.addLayout(stats_row)

        desc_row = QHBoxLayout()
        desc_row.setSpacing(8)
        self.desc_edit = QTextEdit()
        self.desc_edit.setPlaceholderText("Project description and methodology notes...")
        self.desc_edit.setMaximumHeight(54)
        btn_save_desc = QPushButton("Save Note")
        btn_save_desc.setProperty("class", "SecondaryBtn")
        btn_save_desc.clicked.connect(self._save_description)
        desc_row.addWidget(self.desc_edit, 1)
        desc_row.addWidget(btn_save_desc, 0, Qt.AlignTop)
        sc.addLayout(desc_row)
        root.addWidget(showcase)

        # ---- Export Genome Files Area ----
        exp_card = QFrame()
        exp_card.setProperty("class", "Card")
        ec = QVBoxLayout(exp_card)
        ec.setSpacing(8)

        exp_top = QHBoxLayout()
        exp_top.setSpacing(8)
        exp_title = QLabel("Export Project Genome & Protein Files")
        exp_title.setProperty("class", "SectionAccent")
        exp_top.addWidget(exp_title)
        exp_top.addStretch()

        self.db_filter = QComboBox()
        self.db_filter.addItems(["All Databases", "RefSeq", "GenBank", "Local"])
        self.db_filter.currentTextChanged.connect(self.refresh)

        self.chk_select_all = QCheckBox("Select All")
        self.chk_select_all.toggled.connect(self._toggle_select_all)

        exp_top.addWidget(QLabel("Database:"))
        exp_top.addWidget(self.db_filter)
        exp_top.addWidget(self.chk_select_all)
        ec.addLayout(exp_top)

        self.file_table = QTableWidget(0, 7)
        self.file_table.setHorizontalHeaderLabels([
            "", "Database", "Accession", "Organism", "Level", "Files on Disk", "Proteins",
        ])
        self.file_table.verticalHeader().setVisible(False)
        self.file_table.verticalHeader().setDefaultSectionSize(25)
        self.file_table.setAlternatingRowColors(True)
        self.file_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.file_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.file_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.file_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        ec.addWidget(self.file_table, 1)

        ctl = QHBoxLayout()
        ctl.setSpacing(8)
        ctl.addWidget(QLabel("Format:"))
        self.fmt_combo = QComboBox()
        self.fmt_combo.addItems(["original", ".fasta", ".faa", ".fna", ".gff3", ".gbff", ".txt"])
        self.chk_phylo = QCheckBox("Phylogeny-ready headers")
        self.chk_phylo.setToolTip("Standardizes FASTA headers as >ID|Accession|Organism|Name for MAFFT / IQ-TREE")

        self.btn_export_dir = QPushButton("Export Files")
        self.btn_export_dir.setProperty("class", "SecondaryBtn")
        self.btn_export_dir.clicked.connect(lambda: self._run_export(as_zip=False))

        self.btn_export_zip = QPushButton("Export Files as ZIP")
        self.btn_export_zip.setProperty("class", "SuccessBtn")
        self.btn_export_zip.clicked.connect(lambda: self._run_export(as_zip=True))

        ctl.addWidget(self.fmt_combo)
        ctl.addWidget(self.chk_phylo)
        ctl.addStretch()
        ctl.addWidget(self.btn_export_dir)
        ctl.addWidget(self.btn_export_zip)
        ec.addLayout(ctl)
        root.addWidget(exp_card, 1)

        self.refresh()

    def _make_stat_card(self, parent_layout: QHBoxLayout, label_text: str) -> QLabel:
        card = QFrame()
        card.setProperty("class", "MiniStatCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(2)
        k = QLabel(label_text)
        k.setProperty("class", "StatLabel")
        v = QLabel("-")
        v.setProperty("class", "StatValue")
        lay.addWidget(k)
        lay.addWidget(v)
        parent_layout.addWidget(card, 1)
        return v

    def refresh(self) -> None:
        proj = self.ctx.project_service.get_active_project()
        if not proj or proj.id is None:
            self.file_table.setRowCount(0)
            return

        metrics = self.ctx.repo.get_dashboard_metrics(proj.id)
        disk_b = self.ctx.project_service.get_project_disk_bytes(proj.id)
        self.lbl_name.setText(proj.name)
        self.lbl_version.setText(f"v{proj.export_version}")
        self.lbl_creator.setText(proj.creator or "Researcher")
        self.lbl_created.setText((proj.created_at or "")[:16].replace("T", " "))
        self.lbl_size.setText(_fmt_bytes(disk_b))
        self.lbl_counts.setText(
            f"{metrics['total_assemblies']} genomes · {metrics['total_proteins']:,} proteins"
        )
        if not self.desc_edit.hasFocus():
            self.desc_edit.setPlainText(proj.description or "")

        db_sel = self.db_filter.currentText()
        db_arg = None if db_sel == "All Databases" else db_sel
        self._assemblies = self.ctx.repo.list_assemblies(proj.id, db_source=db_arg)
        summary_map = {r["assembly_id"]: r for r in self.ctx.repo.get_organism_summary_rows(proj.id)}

        self.file_table.setRowCount(len(self._assemblies))
        for i, asm in enumerate(self._assemblies):
            assert asm.id is not None
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Checked if self.chk_select_all.isChecked() else Qt.Unchecked)
            chk.setData(Qt.UserRole, asm.id)
            self.file_table.setItem(i, 0, chk)

            disk_files = 0
            if asm.local_dir and Path(asm.local_dir).exists():
                disk_files = len([f for f in Path(asm.local_dir).iterdir() if f.is_file()])
            prot_cnt = summary_map.get(asm.id, {}).get("total_proteins", 0)

            vals = [
                asm.db_source,
                asm.primary_accession,
                asm.organism_name or asm.primary_accession,
                asm.assembly_level or "-",
                f"{disk_files} file(s)" if disk_files else "Not downloaded",
                f"{prot_cnt:,}",
            ]
            for j, v in enumerate(vals, start=1):
                self.file_table.setItem(i, j, QTableWidgetItem(v))

    def _toggle_select_all(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for r in range(self.file_table.rowCount()):
            it = self.file_table.item(r, 0)
            if it is not None:
                it.setCheckState(state)

    def _save_description(self) -> None:
        proj = self.ctx.project_service.get_active_project()
        if not proj:
            return
        proj.description = self.desc_edit.toPlainText().strip()
        self.ctx.repo.update_project(proj)
        self.project_updated.emit()
        QMessageBox.information(self, "Saved", "Project description saved.")

    def _backup_db(self) -> None:
        dest = self.ctx.project_service.backup_database()
        QMessageBox.information(self, "Backup Created", f"SQLite backup saved to:\n{dest}")

    def _selected_assembly_ids(self) -> List[int]:
        ids: List[int] = []
        for r in range(self.file_table.rowCount()):
            it = self.file_table.item(r, 0)
            if it is not None and it.checkState() == Qt.Checked:
                ids.append(int(it.data(Qt.UserRole)))
        return ids

    def trigger_quick_export(self) -> None:
        self._run_export(as_zip=True)

    def _run_export(self, as_zip: bool) -> None:
        proj = self.ctx.project_service.get_active_project()
        if not proj or proj.id is None:
            return
        asm_ids = self._selected_assembly_ids()
        if not asm_ids:
            QMessageBox.information(self, "Select Files", "Check at least one genome row to export (or click Select All).")
            return
        dest_dir = QFileDialog.getExistingDirectory(self, "Choose Export Destination Folder", self.ctx.config.reports_dir)
        if not dest_dir:
            return

        fmt = self.fmt_combo.currentText()
        try:
            outcome = self.ctx.export_service.export_project_files(
                project_id=proj.id,
                assembly_ids=asm_ids,
                destination_dir=Path(dest_dir),
                as_zip=as_zip,
                target_format=fmt,
                phylogeny_headers=self.chk_phylo.isChecked(),
            )
            self.refresh()
            self.project_updated.emit()

            warn_text = ""
            if outcome.warnings:
                warn_text = "\n\nSkipped incompatible files:\n• " + "\n• ".join(outcome.warnings[:8])

            box = QMessageBox(self)
            box.setWindowTitle("Export Complete")
            box.setText(
                f"Exported {outcome.exported_count} file(s) (version v{outcome.version_used}, format: {fmt}) "
                f"with analysis_manifest.json.\n\nSaved to:\n{outcome.output_path}{warn_text}"
            )
            btn_open = box.addButton("Show in Folder", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Ok)
            box.exec()
            if box.clickedButton() == btn_open:
                reveal_in_file_manager(outcome.output_path)
        except Exception as exc:
            QMessageBox.critical(self, "Export Error", str(exc))
