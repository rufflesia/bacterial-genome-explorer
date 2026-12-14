from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.domain.models.entities import AnalysisStatus, Assembly, DownloadStatus, MatchConfidence
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.reporting.csv_exporter import export_project_to_csv_bundle
from app.reporting.excel_exporter import export_project_to_excel
from app.ui.dialogs.protein_search_dialog import ProteinSearchDialog
from app.ui.qt_worker import run_in_qthread


class ExplorerPage(QWidget):
    """Compact unified workspace:
    1. Search & add bacteria from NCBI (or CSV/Excel)
    2. Select bacteria and click 'Search Proteins...' or 'Download Genomes'
    3. Select found proteins / WP_ IDs directly in results to download Protein FASTA,
       exact Coding Gene DNA (.fna), or Full Genome via NCBI API."""

    workspace_updated = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._candidates: List[Dict[str, Any]] = []
        self._assemblies_cache: List[Assembly] = []
        self._checked_assembly_ids: set[int] = set()
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 10)
        root.setSpacing(8)

        # ---- Top Header + Compact Project Switcher ----
        header = QHBoxLayout()
        header.setSpacing(8)
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("Genome & Protein Explorer")
        title.setProperty("class", "PageTitle")
        sub = QLabel("Find bacteria on NCBI, search proteins, and download exact WP_ gene/genome sequences.")
        sub.setProperty("class", "PageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        header.addLayout(title_col, 1)

        proj_lbl = QLabel("Project:")
        proj_lbl.setProperty("class", "MutedText")
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(165)
        self.project_combo.setMaximumWidth(230)
        self.project_combo.currentIndexChanged.connect(self._on_project_combo_changed)
        btn_new_proj = QPushButton("+ New")
        btn_new_proj.setProperty("class", "SecondaryBtn")
        btn_new_proj.clicked.connect(self._create_quick_project)
        header.addWidget(proj_lbl)
        header.addWidget(self.project_combo)
        header.addWidget(btn_new_proj)
        root.addLayout(header)

        # ---- Compact NCBI Search Bar + Collapsible Drawer ----
        search_card = QFrame()
        search_card.setProperty("class", "Card")
        sc_lay = QVBoxLayout(search_card)
        sc_lay.setContentsMargins(4, 2, 4, 2)
        sc_lay.setSpacing(6)

        s_row = QHBoxLayout()
        s_row.setSpacing(6)
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Search NCBI by bacteria name or accession (e.g., Escherichia coli, GCF_000006885.1)...")
        self.query_edit.returnPressed.connect(self._search_ncbi)

        self.btn_search = QPushButton("Search NCBI")
        self.btn_search.clicked.connect(self._search_ncbi)

        self.btn_batch = QPushButton("Import CSV/Excel")
        self.btn_batch.setProperty("class", "SecondaryBtn")
        self.btn_batch.clicked.connect(self._import_batch)

        self.btn_toggle_cand = QPushButton("Hide")
        self.btn_toggle_cand.setProperty("class", "SecondaryBtn")
        self.btn_toggle_cand.setVisible(False)
        self.btn_toggle_cand.clicked.connect(self._toggle_candidates_panel)

        s_row.addWidget(self.query_edit, 1)
        s_row.addWidget(self.btn_search)
        s_row.addWidget(self.btn_batch)
        s_row.addWidget(self.btn_toggle_cand)
        sc_lay.addLayout(s_row)

        self.cand_panel = QWidget()
        cp_lay = QVBoxLayout(self.cand_panel)
        cp_lay.setContentsMargins(0, 4, 0, 0)
        cp_lay.setSpacing(5)

        cp_bar = QHBoxLayout()
        self.cand_info_lbl = QLabel("NCBI search results (RefSeq GCF_ first):")
        self.cand_info_lbl.setProperty("class", "MutedText")
        self.btn_add_cand = QPushButton("Add Checked Bacteria")
        self.btn_add_cand.setProperty("class", "SuccessBtn")
        self.btn_add_cand.clicked.connect(self._add_checked_candidates)
        cp_bar.addWidget(self.cand_info_lbl, 1)
        cp_bar.addWidget(self.btn_add_cand)
        cp_lay.addLayout(cp_bar)

        self.cand_table = QTableWidget(0, 8)
        self.cand_table.setHorizontalHeaderLabels(
            ["", "Accession", "RefSeq", "Organism", "TaxID", "Level", "Size (bp)", "Release"]
        )
        self.cand_table.verticalHeader().setVisible(False)
        self.cand_table.verticalHeader().setDefaultSectionSize(25)
        self.cand_table.setAlternatingRowColors(True)
        self.cand_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.cand_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.cand_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.cand_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.cand_table.setMaximumHeight(155)
        cp_lay.addWidget(self.cand_table)
        self.cand_panel.setVisible(False)
        sc_lay.addWidget(self.cand_panel)
        root.addWidget(search_card)

        # ---- Main Vertical Splitter ----
        splitter = QSplitter(Qt.Vertical)

        # Top Pane: Workspace Bacteria
        top_pane = QWidget()
        tp_lay = QVBoxLayout(top_pane)
        tp_lay.setContentsMargins(0, 0, 0, 0)
        tp_lay.setSpacing(6)

        action_bar = QHBoxLayout()
        action_bar.setSpacing(6)
        self.sel_badge = QLabel("0 / 0 selected")
        self.sel_badge.setProperty("class", "BadgePill")

        self.btn_search_proteins = QPushButton("Search Proteins...")
        self.btn_search_proteins.clicked.connect(self._open_protein_search_dialog)

        self.btn_download_sel = QPushButton("Download Genomes")
        self.btn_download_sel.setProperty("class", "SecondaryBtn")
        self.btn_download_sel.clicked.connect(self._download_selected_genomes)

        self.btn_select_all = QPushButton("All")
        self.btn_select_all.setProperty("class", "SecondaryBtn")
        self.btn_select_all.clicked.connect(lambda: self._set_all_bacteria_checked(True))

        self.btn_clear_sel = QPushButton("None")
        self.btn_clear_sel.setProperty("class", "SecondaryBtn")
        self.btn_clear_sel.clicked.connect(lambda: self._set_all_bacteria_checked(False))

        self.btn_remove_sel = QPushButton("Remove")
        self.btn_remove_sel.setProperty("class", "DangerBtn")
        self.btn_remove_sel.clicked.connect(self._remove_selected_bacteria)

        self.btn_export_xlsx = QPushButton("Excel")
        self.btn_export_xlsx.setProperty("class", "SecondaryBtn")
        self.btn_export_xlsx.clicked.connect(self._export_excel)

        self.btn_export_csv = QPushButton("CSV")
        self.btn_export_csv.setProperty("class", "SecondaryBtn")
        self.btn_export_csv.clicked.connect(self._export_csv)

        for w in (
            self.sel_badge,
            self.btn_search_proteins,
            self.btn_download_sel,
            self.btn_select_all,
            self.btn_clear_sel,
            self.btn_remove_sel,
        ):
            action_bar.addWidget(w)
        action_bar.addStretch()
        action_bar.addWidget(self.btn_export_xlsx)
        action_bar.addWidget(self.btn_export_csv)
        tp_lay.addLayout(action_bar)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self.status_lbl = QLabel("Ready — add bacteria above, select them, and click 'Search Proteins...'.")
        self.status_lbl.setProperty("class", "MutedText")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedWidth(180)
        self.progress.setVisible(False)
        prog_row.addWidget(self.status_lbl, 1)
        prog_row.addWidget(self.progress)
        tp_lay.addLayout(prog_row)

        self.bacteria_table = QTableWidget(0, 9)
        self.bacteria_table.setHorizontalHeaderLabels([
            "", "Organism", "Accession", "RefSeq", "Level",
            "Download", "Proteins", "WP_ IDs", "Analysis",
        ])
        self.bacteria_table.verticalHeader().setVisible(False)
        self.bacteria_table.verticalHeader().setDefaultSectionSize(26)
        self.bacteria_table.setAlternatingRowColors(True)
        self.bacteria_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.bacteria_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.bacteria_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.bacteria_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.bacteria_table.itemChanged.connect(self._on_bacteria_item_changed)
        tp_lay.addWidget(self.bacteria_table, 1)

        splitter.addWidget(top_pane)

        # Bottom Pane: Found Proteins + WP_ Download Toolbar + Tabs
        bottom_pane = QWidget()
        bp_lay = QVBoxLayout(bottom_pane)
        bp_lay.setContentsMargins(0, 4, 0, 0)
        bp_lay.setSpacing(6)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.result_search = QLineEdit()
        self.result_search.setPlaceholderText("Filter results by protein, WP_ ID, gene, or organism...")
        self.result_search.textChanged.connect(self._apply_result_filters)

        self.conf_filter = QComboBox()
        self.conf_filter.addItems(["All Confidence", "CONFIRMED", "HIGH_CONFIDENCE", "POSSIBLE", "ANNOTATION_ONLY", "ANALYSIS_FAILED"])
        self.conf_filter.currentTextChanged.connect(self._apply_result_filters)

        self.chk_only_selected = QCheckBox("Checked bacteria")
        self.chk_only_selected.toggled.connect(self._refresh_bottom_tabs)

        self.btn_wp_sel_all = QPushButton("All")
        self.btn_wp_sel_all.setProperty("class", "SecondaryBtn")
        self.btn_wp_sel_all.setToolTip("Check all visible proteins in current tab")
        self.btn_wp_sel_all.clicked.connect(lambda: self._set_visible_proteins_checked(True))

        self.btn_wp_sel_none = QPushButton("None")
        self.btn_wp_sel_none.setProperty("class", "SecondaryBtn")
        self.btn_wp_sel_none.setToolTip("Uncheck all proteins in current tab")
        self.btn_wp_sel_none.clicked.connect(lambda: self._set_visible_proteins_checked(False))

        self.btn_download_wp = QPushButton("Download Selected WP_")
        self.btn_download_wp.setProperty("class", "SuccessBtn")
        wp_menu = QMenu(self)
        act_gene = wp_menu.addAction("Protein FASTA + Coding Gene DNA (.faa + .fna via WP_ API)")
        act_genome = wp_menu.addAction("Protein + Coding DNA + Full Genome (via WP_ API)")
        act_gene.triggered.connect(lambda: self._download_checked_wp_proteins(include_full_genome=False))
        act_genome.triggered.connect(lambda: self._download_checked_wp_proteins(include_full_genome=True))
        self.btn_download_wp.setMenu(wp_menu)

        filter_row.addWidget(self.result_search, 1)
        filter_row.addWidget(self.conf_filter)
        filter_row.addWidget(self.chk_only_selected)
        filter_row.addWidget(self.btn_wp_sel_all)
        filter_row.addWidget(self.btn_wp_sel_none)
        filter_row.addWidget(self.btn_download_wp)
        bp_lay.addLayout(filter_row)

        self.bottom_tabs = QTabWidget()

        self.matches_table = QTableWidget(0, 14)
        self.matches_table.setHorizontalHeaderLabels([
            "", "Organism", "Assembly", "Target", "Protein Name", "Accession", "WP_ Accession",
            "Gene", "Length", "Method", "Identity %", "Coverage %", "E-value", "Confidence",
        ])
        self.matches_table.verticalHeader().setVisible(False)
        self.matches_table.verticalHeader().setDefaultSectionSize(25)
        self.matches_table.setAlternatingRowColors(True)
        self.matches_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.matches_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.matches_table.setSortingEnabled(True)
        self.matches_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.matches_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)

        self.wp_table = QTableWidget(0, 6)
        self.wp_table.setHorizontalHeaderLabels(["", "Organism", "Assembly", "WP_ Accession", "Protein Name", "Gene"])
        self.wp_table.verticalHeader().setVisible(False)
        self.wp_table.verticalHeader().setDefaultSectionSize(25)
        self.wp_table.setAlternatingRowColors(True)
        self.wp_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.wp_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.wp_table.setSortingEnabled(True)
        self.wp_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.wp_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)

        self.bottom_tabs.addTab(self.matches_table, "Protein Results (0)")
        self.bottom_tabs.addTab(self.wp_table, "WP_ Accessions (0)")
        self.bottom_tabs.addTab(self.log_box, "Activity Log")
        bp_lay.addWidget(self.bottom_tabs, 1)

        splitter.addWidget(bottom_pane)
        splitter.setSizes([250, 230])
        root.addWidget(splitter, 1)

        self.refresh()

    # ---------------- Project Helpers ----------------
    def _ensure_active_project(self) -> int:
        pid = self.ctx.project_service.active_project_id
        if pid is not None:
            return pid
        projs = self.ctx.project_service.list_projects()
        if projs:
            self.ctx.project_service.open_project(projs[0].id)  # type: ignore[arg-type]
            return projs[0].id  # type: ignore[return-value]
        created = self.ctx.project_service.create_project("Default Project", "Auto-created workspace")
        return created.id  # type: ignore[return-value]

    def _refresh_project_combo(self) -> None:
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        projs = self.ctx.project_service.list_projects()
        active_id = self.ctx.project_service.active_project_id
        active_idx = 0
        for idx, p in enumerate(projs):
            self.project_combo.addItem(p.name, p.id)
            if p.id == active_id:
                active_idx = idx
        if projs:
            self.project_combo.setCurrentIndex(active_idx)
        self.project_combo.blockSignals(False)

    def _on_project_combo_changed(self, idx: int) -> None:
        pid = self.project_combo.itemData(idx)
        if pid is not None and pid != self.ctx.project_service.active_project_id:
            self.ctx.project_service.open_project(int(pid))
            self._checked_assembly_ids.clear()
            self.refresh()
            self.workspace_updated.emit()

    def _create_quick_project(self) -> None:
        name, ok = QInputDialog.getText(self, "New Project", "Enter new project name:")
        if ok and name.strip():
            try:
                self.ctx.project_service.create_project(name.strip(), "")
                self._checked_assembly_ids.clear()
                self.refresh()
                self.workspace_updated.emit()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    # ---------------- Table Refresh ----------------
    def refresh(self) -> None:
        self._ensure_active_project()
        self._refresh_project_combo()
        self._refresh_bacteria_table()
        self._refresh_bottom_tabs()

    def _refresh_bacteria_table(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            self.bacteria_table.setRowCount(0)
            self._assemblies_cache = []
            self._update_selection_badge()
            return

        self._assemblies_cache = self.ctx.repo.list_assemblies(pid)
        summary_by_id = {r["assembly_id"]: r for r in self.ctx.repo.get_organism_summary_rows(pid)}

        valid_ids = {a.id for a in self._assemblies_cache if a.id is not None}
        self._checked_assembly_ids &= valid_ids

        self.bacteria_table.blockSignals(True)
        self.bacteria_table.setRowCount(len(self._assemblies_cache))
        for row, asm in enumerate(self._assemblies_cache):
            assert asm.id is not None
            info = summary_by_id.get(asm.id, {})

            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Checked if asm.id in self._checked_assembly_ids else Qt.Unchecked)
            chk.setData(Qt.UserRole, asm.id)
            self.bacteria_table.setItem(row, 0, chk)

            self.bacteria_table.setItem(row, 1, QTableWidgetItem(asm.organism_name or asm.primary_accession))
            self.bacteria_table.setItem(row, 2, QTableWidgetItem(asm.primary_accession))
            self.bacteria_table.setItem(row, 3, QTableWidgetItem(asm.refseq_accession or "-"))
            self.bacteria_table.setItem(row, 4, QTableWidgetItem(asm.assembly_level or "-"))

            dl_item = QTableWidgetItem(asm.download_status.value)
            if asm.download_status == DownloadStatus.COMPLETED:
                dl_item.setForeground(QColor("#34D399"))
            elif asm.download_status == DownloadStatus.FAILED:
                dl_item.setForeground(QColor("#F87171"))
            self.bacteria_table.setItem(row, 5, dl_item)

            self.bacteria_table.setItem(row, 6, QTableWidgetItem(f"{info.get('total_proteins', 0):,}"))
            self.bacteria_table.setItem(row, 7, QTableWidgetItem(f"{info.get('total_wp_ids', 0):,}"))

            an_item = QTableWidgetItem(asm.analysis_status.value)
            if asm.analysis_status == AnalysisStatus.COMPLETED:
                an_item.setForeground(QColor("#34D399"))
            elif asm.analysis_status == AnalysisStatus.FAILED:
                an_item.setForeground(QColor("#F87171"))
            self.bacteria_table.setItem(row, 8, an_item)

        self.bacteria_table.blockSignals(False)
        self._update_selection_badge()

    def _on_bacteria_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        aid = item.data(Qt.UserRole)
        if aid is None:
            return
        if item.checkState() == Qt.Checked:
            self._checked_assembly_ids.add(int(aid))
        else:
            self._checked_assembly_ids.discard(int(aid))
        self._update_selection_badge()
        if self.chk_only_selected.isChecked():
            self._refresh_bottom_tabs()

    def _set_all_bacteria_checked(self, checked: bool) -> None:
        self._checked_assembly_ids = (
            {a.id for a in self._assemblies_cache if a.id is not None} if checked else set()
        )
        self._refresh_bacteria_table()
        if self.chk_only_selected.isChecked():
            self._refresh_bottom_tabs()

    def _selected_assemblies(self) -> List[Assembly]:
        return [a for a in self._assemblies_cache if a.id in self._checked_assembly_ids]

    def _update_selection_badge(self) -> None:
        n = len(self._checked_assembly_ids)
        total = len(self._assemblies_cache)
        self.sel_badge.setText(f"{n} / {total} selected")
        has_sel = n > 0 and not self._busy
        self.btn_search_proteins.setEnabled(total > 0 and not self._busy)
        self.btn_download_sel.setEnabled(has_sel)
        self.btn_remove_sel.setEnabled(has_sel)
        self.btn_download_wp.setEnabled(not self._busy)

    def _refresh_bottom_tabs(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        filter_ids = sorted(self._checked_assembly_ids) if (self.chk_only_selected.isChecked() and self._checked_assembly_ids) else None
        asm_map = {a.id: a for a in self._assemblies_cache if a.id is not None}

        matches = self.ctx.repo.list_protein_matches(pid, assembly_ids=filter_ids)
        self.matches_table.setSortingEnabled(False)
        self.matches_table.setRowCount(len(matches))
        for i, m in enumerate(matches):
            asm = asm_map.get(m.assembly_id)
            preferred_asm = (asm.refseq_accession or asm.primary_accession) if asm else ""
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Unchecked)
            chk.setData(Qt.UserRole, {
                "wp_accession": m.wp_accession or "",
                "protein_accession": m.protein_accession,
                "assembly_accession": preferred_asm,
                "assembly_id": str(m.assembly_id),
            })
            self.matches_table.setItem(i, 0, chk)

            vals = [
                asm.organism_name if asm else "",
                asm.primary_accession if asm else "",
                m.family_name,
                m.protein_name or m.notes,
                m.protein_accession,
                m.wp_accession or "",
                m.gene_name or "",
                str(m.protein_length),
                m.match_method.value,
                "" if m.identity is None else f"{m.identity:.1f}",
                "" if m.coverage is None else f"{m.coverage:.1f}",
                "" if m.evalue is None else f"{m.evalue:.2e}",
                m.confidence.value,
            ]
            for j, v in enumerate(vals, start=1):
                cell = QTableWidgetItem(v)
                if j == 13:
                    if m.confidence in (MatchConfidence.CONFIRMED, MatchConfidence.HIGH_CONFIDENCE):
                        cell.setForeground(QColor("#34D399"))
                    elif m.confidence == MatchConfidence.ANNOTATION_ONLY:
                        cell.setForeground(QColor("#FBBF24"))
                    elif m.confidence == MatchConfidence.ANALYSIS_FAILED:
                        cell.setForeground(QColor("#F87171"))
                self.matches_table.setItem(i, j, cell)
        self.matches_table.setSortingEnabled(True)
        self.bottom_tabs.setTabText(0, f"Protein Results ({len(matches)})")

        wps = self.ctx.repo.list_wp_accessions(pid, assembly_ids=filter_ids)
        self.wp_table.setSortingEnabled(False)
        self.wp_table.setRowCount(len(wps))
        for i, w in enumerate(wps):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Unchecked)
            chk.setData(Qt.UserRole, {
                "wp_accession": str(w.get("wp_accession") or ""),
                "protein_accession": str(w.get("wp_accession") or ""),
                "assembly_accession": str(w.get("assembly_accession") or ""),
                "assembly_id": str(w.get("assembly_id") or ""),
            })
            self.wp_table.setItem(i, 0, chk)
            for j, k in enumerate(["organism_name", "assembly_accession", "wp_accession", "protein_name", "gene_name"], start=1):
                self.wp_table.setItem(i, j, QTableWidgetItem(str(w.get(k) or "")))
        self.wp_table.setSortingEnabled(True)
        self.bottom_tabs.setTabText(1, f"WP_ Accessions ({len(wps)})")

        self._apply_result_filters()

    def _apply_result_filters(self) -> None:
        q = self.result_search.text().strip().lower()
        conf = self.conf_filter.currentText()
        for r in range(self.matches_table.rowCount()):
            txt = " ".join(
                (self.matches_table.item(r, c).text() if self.matches_table.item(r, c) else "")
                for c in range(1, self.matches_table.columnCount())
            ).lower()
            c_item = self.matches_table.item(r, 13)
            ok = (not q or q in txt) and (conf == "All Confidence" or (c_item is not None and c_item.text() == conf))
            self.matches_table.setRowHidden(r, not ok)

        for r in range(self.wp_table.rowCount()):
            txt = " ".join(
                (self.wp_table.item(r, c).text() if self.wp_table.item(r, c) else "")
                for c in range(1, self.wp_table.columnCount())
            ).lower()
            self.wp_table.setRowHidden(r, bool(q) and q not in txt)

    def _active_protein_table(self) -> QTableWidget:
        return self.wp_table if self.bottom_tabs.currentIndex() == 1 else self.matches_table

    def _set_visible_proteins_checked(self, checked: bool) -> None:
        tbl = self._active_protein_table()
        state = Qt.Checked if checked else Qt.Unchecked
        for r in range(tbl.rowCount()):
            if not tbl.isRowHidden(r):
                it = tbl.item(r, 0)
                if it is not None:
                    it.setCheckState(state)

    def _collect_checked_wp_items(self) -> List[Dict[str, str]]:
        tbl = self._active_protein_table()
        items: List[Dict[str, str]] = []
        for r in range(tbl.rowCount()):
            chk = tbl.item(r, 0)
            if chk is not None and chk.checkState() == Qt.Checked:
                data = chk.data(Qt.UserRole)
                if isinstance(data, dict):
                    items.append(data)
        if not items:
            # Fallback to highlighted rows if user clicked rows without ticking checkboxes
            for r in sorted({idx.row() for idx in tbl.selectedIndexes()}):
                chk = tbl.item(r, 0)
                if chk is not None and isinstance(chk.data(Qt.UserRole), dict):
                    items.append(chk.data(Qt.UserRole))
        return items

    # ---------------- WP_ Protein & Coding DNA / Genome Download ----------------
    def _download_checked_wp_proteins(self, include_full_genome: bool = False) -> None:
        if self._busy:
            return
        pid = self._ensure_active_project()
        items = self._collect_checked_wp_items()
        if not items:
            QMessageBox.information(
                self,
                "Select Proteins",
                "Check one or more found proteins (or WP_ rows) in the table below first.",
            )
            return

        mode_label = "protein + coding DNA + full genome" if include_full_genome else "protein FASTA + coding gene DNA"
        self._set_busy(True, f"Downloading {mode_label} for {len(items)} protein(s) via NCBI API...")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.log_box.append(f"\n=== WP_ API Download ({mode_label}) for {len(items)} item(s) ===")

        def work(emit_prog):
            return self.ctx.workflow_service.download_selected_wp_proteins(
                project_id=pid,
                items=items,
                include_full_genome=include_full_genome,
                on_progress=emit_prog,
            )

        def on_prog(pct: float, msg: str):
            self.progress.setValue(int(pct))
            self.status_lbl.setText(msg)
            self.log_box.append(f"  {msg}")

        def done(res: Dict[str, Any]):
            self._set_busy(
                False,
                f"WP_ download finished: {res['succeeded']}/{res['total']} succeeded, {res['failed']} failed.",
            )
            self.log_box.append(
                f"=== WP_ Download finished: {res['succeeded']} succeeded, {res['failed']} failed ==="
            )
            for d in res.get("saved_dirs", []):
                self.log_box.append(f"  Saved to: {d}")
            for err_msg in res.get("errors", []):
                self.log_box.append(f"  ERROR: {err_msg}")
            self.refresh()
            self.workspace_updated.emit()

            if res["succeeded"] > 0:
                first_dir = res["saved_dirs"][0]
                box = QMessageBox(self)
                box.setWindowTitle("WP_ Download Complete")
                box.setText(
                    f"Downloaded {res['succeeded']} of {res['total']} protein package(s).\n\n"
                    f"Saved in:\n{Path(first_dir).parent}"
                )
                btn_open = box.addButton("Show in Folder", QMessageBox.ActionRole)
                box.addButton(QMessageBox.Ok)
                box.exec()
                if box.clickedButton() == btn_open:
                    reveal_in_file_manager(first_dir)
            elif res.get("errors"):
                self.bottom_tabs.setCurrentIndex(2)
                QMessageBox.warning(self, "WP_ Download Failed", "\n".join(res["errors"]))

        def err(msg: str):
            self._set_busy(False, f"WP_ download error: {msg}")
            self.log_box.append(f"[ERROR] {msg}")
            self.bottom_tabs.setCurrentIndex(2)
            QMessageBox.critical(self, "WP_ Download Error", msg)

        run_in_qthread(self, work, done, err, on_progress=on_prog)

    # ---------------- Search & Add Bacteria ----------------
    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        self.btn_search.setEnabled(not busy)
        self.btn_batch.setEnabled(not busy)
        self.btn_add_cand.setEnabled(not busy)
        self.progress.setVisible(busy)
        if status_text:
            self.status_lbl.setText(status_text)
        self._update_selection_badge()

    def _toggle_candidates_panel(self) -> None:
        vis = not self.cand_panel.isVisible()
        self.cand_panel.setVisible(vis)
        self.btn_toggle_cand.setText("Hide" if vis else "Results")

    def _search_ncbi(self) -> None:
        q = self.query_edit.text().strip()
        if not q or self._busy:
            return
        self._set_busy(True, f"Searching NCBI for '{q}'...")
        self.progress.setRange(0, 0)
        self.log_box.append(f"[NCBI Search] Querying '{q}'...")

        def work(_emit):
            return self.ctx.organism_service.search_candidates(q, limit=25)

        def done(results: List[Dict[str, Any]]):
            self.progress.setRange(0, 100)
            self._set_busy(False, f"Found {len(results)} assembly candidate(s) for '{q}'.")
            self._candidates = results
            self.cand_table.setRowCount(len(results))
            for i, r in enumerate(results):
                chk = QTableWidgetItem()
                chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                chk.setCheckState(Qt.Checked if len(results) == 1 else Qt.Unchecked)
                self.cand_table.setItem(i, 0, chk)
                for j, k in enumerate(
                    ["primary_accession", "refseq_accession", "organism_name", "taxonomy_id", "assembly_level", "genome_size", "release_date"],
                    start=1,
                ):
                    self.cand_table.setItem(i, j, QTableWidgetItem(str(r.get(k) or "")))
            self.cand_panel.setVisible(True)
            self.btn_toggle_cand.setVisible(True)
            self.btn_toggle_cand.setText("Hide")
            self.cand_info_lbl.setText(f"Found {len(results)} result(s) for '{q}' — check rows and click 'Add Checked Bacteria'.")
            self.log_box.append(f"[NCBI Search] Returned {len(results)} candidate(s).")

        def err(msg: str):
            self.progress.setRange(0, 100)
            self._set_busy(False, f"NCBI search failed: {msg}")
            self.log_box.append(f"[ERROR] NCBI search failed: {msg}")
            self.bottom_tabs.setCurrentIndex(2)
            QMessageBox.critical(self, "NCBI Search Error", msg)

        run_in_qthread(self, work, done, err)

    def _add_checked_candidates(self) -> None:
        pid = self._ensure_active_project()
        checked_rows = [
            r for r in range(self.cand_table.rowCount())
            if self.cand_table.item(r, 0) and self.cand_table.item(r, 0).checkState() == Qt.Checked
        ]
        if not checked_rows:
            checked_rows = sorted({idx.row() for idx in self.cand_table.selectedIndexes()})
        if not checked_rows:
            QMessageBox.information(self, "Select Bacteria", "Check at least one bacterium row to add.")
            return

        user_input = self.query_edit.text().strip()
        added_count = 0
        for r in checked_rows:
            rec = self._candidates[r]
            _, asm = self.ctx.organism_service.register_organism_with_assembly(
                pid, user_input or rec["primary_accession"], rec
            )
            if asm.id is not None:
                self._checked_assembly_ids.add(asm.id)
                added_count += 1

        self.cand_panel.setVisible(False)
        self.btn_toggle_cand.setText("Results")
        self.log_box.append(f"[Workspace] Added {added_count} bacterium/bacteria (auto-selected).")
        self.status_lbl.setText(f"Added {added_count} bacterium/bacteria. Click 'Search Proteins...' to search.")
        self.refresh()
        self.workspace_updated.emit()

    def _import_batch(self) -> None:
        pid = self._ensure_active_project()
        fpath, _ = QFileDialog.getOpenFileName(self, "Import CSV / Excel", "", "Spreadsheets (*.csv *.xlsx *.xls)")
        if not fpath:
            return
        self._set_busy(True, "Importing bacteria from spreadsheet...")
        self.progress.setRange(0, 0)

        def work(_emit):
            return self.ctx.organism_service.import_batch(pid, Path(fpath), auto_select_first=True)

        def done(res):
            self.progress.setRange(0, 100)
            self._set_busy(False, f"Batch import complete: {res['imported']} imported, {len(res['failed'])} failed.")
            self.log_box.append(f"[Import] Imported {res['imported']}, Failed {len(res['failed'])}.")
            for f_item in res["failed"]:
                self.log_box.append(f"  - FAILED {f_item['input']}: {f_item['reason']}")
            self._set_all_bacteria_checked(True)
            self.refresh()
            self.workspace_updated.emit()

        def err(msg: str):
            self.progress.setRange(0, 100)
            self._set_busy(False, f"Import error: {msg}")
            self.log_box.append(f"[ERROR] Batch import: {msg}")
            QMessageBox.critical(self, "Import Error", msg)

        run_in_qthread(self, work, done, err)

    # ---------------- Protein Search / Genome Download / Remove ----------------
    def _open_protein_search_dialog(self) -> None:
        pid = self._ensure_active_project()
        selected = self._selected_assemblies()
        if not selected:
            if not self._assemblies_cache:
                QMessageBox.information(self, "No Bacteria", "Search and add at least one bacterium first.")
                return
            reply = QMessageBox.question(
                self,
                "No Bacteria Checked",
                f"No individual bacteria are checked. Search across all {len(self._assemblies_cache)} bacteria in this project?",
            )
            if reply != QMessageBox.Yes:
                return
            self._set_all_bacteria_checked(True)
            selected = self._selected_assemblies()

        dlg = ProteinSearchDialog(self.ctx, pid, selected, self)
        if dlg.exec() != QDialog.Accepted or dlg.search_request is None:
            return

        req = dlg.search_request
        asm_ids = [a.id for a in selected if a.id is not None]
        fam_ids = [f.id for f in req.families if f.id is not None]
        fam_names = ", ".join(f.name for f in req.families)

        self._set_busy(True, f"Searching [{fam_names}] across {len(asm_ids)} bacteria...")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.log_box.append(f"\n=== Protein Search: [{fam_names}] on {len(asm_ids)} bacteria ===")

        def work(emit_prog):
            return self.ctx.workflow_service.run_protein_analysis(
                project_id=pid,
                enable_annotation=req.enable_annotation,
                enable_blastp=req.enable_blastp,
                enable_hmmer=req.enable_hmmer,
                incremental=False,
                assembly_ids=asm_ids,
                family_ids=fam_ids,
                auto_download_missing=req.auto_download_missing,
                on_progress=emit_prog,
            )

        def on_prog(pct: float, msg: str):
            self.progress.setValue(int(pct))
            self.status_lbl.setText(msg)
            self.log_box.append(f"  {msg}")

        def done(run):
            self._set_busy(
                False,
                f"Search finished ({run.status.value}): {run.completed_assemblies}/{run.total_assemblies} ok, {run.failed_assemblies} failed.",
            )
            self.log_box.append(f"=== Run #{run.id} finished: {run.status.value} ===")
            if run.error_message:
                self.log_box.append(f"Failure Details:\n{run.error_message}")
            self.refresh()
            self.workspace_updated.emit()

            if run.failed_assemblies > 0:
                self.bottom_tabs.setCurrentIndex(2)
                QMessageBox.warning(
                    self,
                    "Analysis Completed with Errors",
                    f"Completed: {run.completed_assemblies} | Failed: {run.failed_assemblies}\n\n"
                    f"{run.error_message or 'See Activity Log.'}",
                )
            else:
                self.bottom_tabs.setCurrentIndex(0)

        def err(msg: str):
            self._set_busy(False, f"Protein search error: {msg}")
            self.log_box.append(f"[ERROR] {msg}")
            self.bottom_tabs.setCurrentIndex(2)
            QMessageBox.critical(self, "Protein Search Failed", msg)

        run_in_qthread(self, work, done, err, on_progress=on_prog)

    def _download_selected_genomes(self) -> None:
        pid = self._ensure_active_project()
        selected = self._selected_assemblies()
        if not selected:
            return
        asm_ids = [a.id for a in selected if a.id is not None]
        self._set_busy(True, f"Downloading full genome packages for {len(asm_ids)} bacteria...")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.log_box.append(f"\n=== Downloading {len(asm_ids)} genome package(s) ===")

        def work(emit_prog):
            return self.ctx.workflow_service.download_project_assemblies(
                project_id=pid,
                assembly_ids=asm_ids,
                incremental=False,
                on_progress=emit_prog,
            )

        def on_prog(pct: float, msg: str):
            self.progress.setValue(int(pct))
            self.status_lbl.setText(msg)

        def done(res: Dict[str, int]):
            self._set_busy(False, f"Downloads finished: {res['succeeded']}/{res['total']} succeeded, {res['failed']} failed.")
            self.log_box.append(f"=== Download complete: {res['succeeded']} ok, {res['failed']} failed ===")
            self.refresh()
            self.workspace_updated.emit()

        def err(msg: str):
            self._set_busy(False, f"Download error: {msg}")
            self.log_box.append(f"[ERROR] Download failed: {msg}")
            self.bottom_tabs.setCurrentIndex(2)
            QMessageBox.critical(self, "Download Failed", msg)

        run_in_qthread(self, work, done, err, on_progress=on_prog)

    def _remove_selected_bacteria(self) -> None:
        selected = self._selected_assemblies()
        if not selected:
            return
        reply = QMessageBox.question(
            self,
            "Remove Selected Bacteria",
            f"Remove {len(selected)} selected bacterium/bacteria and their results from this project?",
        )
        if reply != QMessageBox.Yes:
            return
        for a in selected:
            if a.id is not None:
                self.ctx.repo.delete_assembly(a.id)
                self._checked_assembly_ids.discard(a.id)
        self.refresh()
        self.workspace_updated.emit()

    def _export_excel(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        out, _ = QFileDialog.getSaveFileName(
            self,
            "Save Excel Report",
            str(Path(self.ctx.config.reports_dir) / "Bacterial_Genome_Analysis.xlsx"),
            "Excel (*.xlsx)",
        )
        if out:
            export_project_to_excel(self.ctx.repo, pid, Path(out))
            self.log_box.append(f"[Export] Saved Excel workbook: {out}")
            QMessageBox.information(self, "Export Complete", f"Excel report saved to:\n{out}")

    def _export_csv(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Select CSV Output Folder", self.ctx.config.reports_dir)
        if out_dir:
            export_project_to_csv_bundle(self.ctx.repo, pid, Path(out_dir))
            self.log_box.append(f"[Export] Saved UTF-8-SIG CSV bundle in: {out_dir}")
            QMessageBox.information(self, "Export Complete", f"CSV bundle saved in:\n{out_dir}")
