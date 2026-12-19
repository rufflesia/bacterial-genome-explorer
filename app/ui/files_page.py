from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.analysis.file_inspector import (
    get_genomic_neighbors,
    parse_gff3_features,
    parse_seq_report_jsonl,
    read_file_preview,
)
from app.core.application import ApplicationContext
from app.domain.models.entities import AnalysisStatus, Assembly, MatchConfidence, Protein, ProteinMatch
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.ui.dialogs.protein_search_dialog import ProteinSearchDialog
from app.ui.qt_worker import run_in_qthread


CONFIDENCE_CHIP_STYLE = {
    MatchConfidence.CONFIRMED: "background-color: #064E3B; color: #6EE7B7; border: 1px solid #10B981;",
    MatchConfidence.HIGH_CONFIDENCE: "background-color: #172554; color: #93C5FD; border: 1px solid #3B82F6;",
    MatchConfidence.POSSIBLE: "background-color: #3B2810; color: #FCD34D; border: 1px solid #D97706;",
    MatchConfidence.ANNOTATION_ONLY: "background-color: #3B2810; color: #FBBF24; border: 1px solid #B45309;",
    MatchConfidence.ANALYSIS_FAILED: "background-color: #450A0A; color: #FCA5A5; border: 1px solid #EF4444;",
    MatchConfidence.NO_MATCH: "background-color: #1E293B; color: #94A3B8; border: 1px solid #334155;",
}


class FilesPage(QWidget):
    files_updated = Signal()
    add_new_requested = Signal()
    create_table_requested = Signal(list)

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._assemblies: List[Assembly] = []
        self._proteins: List[Protein] = []
        self._selected_asm: Optional[Assembly] = None
        self._selected_prot: Optional[Protein] = None
        self._preview_file: Optional[Path] = None
        self._preview_next_line: int = 0
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(8)

        # ---- Top Toolbar (Database isolation + Add New + Add Existing + Analyze + Create Table) ----
        top = QHBoxLayout()
        top.setSpacing(6)

        db_lbl = QLabel("Database:")
        db_lbl.setStyleSheet("font-weight: 700; color: #93C5FD;")
        self.db_combo = QComboBox()
        self.db_combo.addItems(["RefSeq", "GenBank", "Local"])
        self.db_combo.setCurrentText(ctx.config.default_database if ctx.config.default_database in ("RefSeq", "GenBank") else "RefSeq")
        self.db_combo.currentTextChanged.connect(self.refresh)

        self.btn_add_new = QPushButton("+ Add New (Search)")
        self.btn_add_new.clicked.connect(self.add_new_requested.emit)

        self.btn_add_existing = QPushButton("Add Existing Files")
        self.btn_add_existing.setProperty("class", "SecondaryBtn")
        self.btn_add_existing.clicked.connect(self._import_existing_files)

        self.btn_analyze = QPushButton("Analyze")
        self.btn_analyze.setProperty("class", "SuccessBtn")
        self.btn_analyze.setToolTip("Analyze checked genomes (or click Select All)")
        self.btn_analyze.clicked.connect(self._run_analyze_dialog)

        self.btn_create_table = QPushButton("Create Table")
        self.btn_create_table.setProperty("class", "SecondaryBtn")
        self.btn_create_table.clicked.connect(self._open_table_builder)

        self.btn_remove = QPushButton("Remove")
        self.btn_remove.setProperty("class", "DangerBtn")
        self.btn_remove.clicked.connect(self._remove_checked_genomes)

        for w in (db_lbl, self.db_combo, self.btn_add_new, self.btn_add_existing, self.btn_analyze, self.btn_create_table):
            top.addWidget(w)
        top.addStretch()
        top.addWidget(self.btn_remove)
        root.addLayout(top)

        # Status & progress strip
        prog_row = QHBoxLayout()
        self.status_lbl = QLabel("Select a genome on the left to inspect linked proteins, code preview, and dataset reports.")
        self.status_lbl.setProperty("class", "MutedText")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(180)
        self.progress.setVisible(False)
        prog_row.addWidget(self.status_lbl, 1)
        prog_row.addWidget(self.progress)
        root.addLayout(prog_row)

        # ---- 3-Pane Splitter: Genomes | Linked Proteins | Smart Inspector ----
        splitter = QSplitter(Qt.Horizontal)

        # Pane 1: Genomes
        p_gen = QWidget()
        gl = QVBoxLayout(p_gen)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(5)
        g_hdr = QHBoxLayout()
        self.lbl_gen_hdr = QLabel("Genomes (0)")
        self.lbl_gen_hdr.setStyleSheet("font-weight: 700; color: #93C5FD;")
        self.chk_gen_all = QCheckBox("All")
        self.chk_gen_all.toggled.connect(self._toggle_all_genomes)
        g_hdr.addWidget(self.lbl_gen_hdr)
        g_hdr.addStretch()
        g_hdr.addWidget(self.chk_gen_all)
        gl.addLayout(g_hdr)

        self.genome_table = QTableWidget(0, 4)
        self.genome_table.setHorizontalHeaderLabels(["", "Accession", "Organism", "Analysis"])
        self.genome_table.verticalHeader().setVisible(False)
        self.genome_table.verticalHeader().setDefaultSectionSize(25)
        self.genome_table.setAlternatingRowColors(True)
        self.genome_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.genome_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.genome_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.genome_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.genome_table.currentCellChanged.connect(self._on_genome_selected)
        gl.addWidget(self.genome_table, 1)
        splitter.addWidget(p_gen)

        # Pane 2: Linked Proteins
        p_prot = QWidget()
        pl = QVBoxLayout(p_prot)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(5)
        p_hdr = QHBoxLayout()
        self.lbl_prot_hdr = QLabel("Proteins (0)")
        self.lbl_prot_hdr.setStyleSheet("font-weight: 700; color: #34D399;")
        self.prot_filter_edit = QLineEdit()
        self.prot_filter_edit.setPlaceholderText("Filter proteins / WP_...")
        self.prot_filter_edit.textChanged.connect(self._filter_protein_table)
        p_hdr.addWidget(self.lbl_prot_hdr)
        p_hdr.addWidget(self.prot_filter_edit, 1)
        pl.addLayout(p_hdr)

        self.protein_table = QTableWidget(0, 4)
        self.protein_table.setHorizontalHeaderLabels(["WP_ / ID", "Protein Name", "Gene", "Type"])
        self.protein_table.verticalHeader().setVisible(False)
        self.protein_table.verticalHeader().setDefaultSectionSize(25)
        self.protein_table.setAlternatingRowColors(True)
        self.protein_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.protein_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.protein_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.protein_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.protein_table.currentCellChanged.connect(self._on_protein_selected)
        pl.addWidget(self.protein_table, 1)
        splitter.addWidget(p_prot)

        # Pane 3: Smart Inspector (Scrollable Genome OR Protein view)
        self.inspector_stack = QTabWidget()
        self.inspector_stack.tabBar().setVisible(False)
        self.genome_inspector = self._build_genome_inspector()
        self.protein_inspector = self._build_protein_inspector()
        self.inspector_stack.addTab(self.genome_inspector, "Genome")
        self.inspector_stack.addTab(self.protein_inspector, "Protein")
        splitter.addWidget(self.inspector_stack)

        splitter.setSizes([280, 290, 500])
        root.addWidget(splitter, 1)
        self.refresh()

    # ---------------- Inspector Builders ----------------
    def _build_genome_inspector(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(6, 0, 6, 6)
        lay.setSpacing(8)

        # Top Metadata + Format Download + Find Protein
        top_card = QFrame()
        top_card.setProperty("class", "Card")
        tc = QVBoxLayout(top_card)
        tc.setSpacing(6)

        h1 = QHBoxLayout()
        self.gi_title = QLabel("Select a genome")
        self.gi_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #F8FAFC;")
        self.gi_db_badge = QLabel("RefSeq")
        self.gi_db_badge.setProperty("class", "BadgePill")
        self.btn_find_protein = QPushButton("Find Protein")
        self.btn_find_protein.clicked.connect(self._toggle_find_protein_bar)
        h1.addWidget(self.gi_title, 1)
        h1.addWidget(self.gi_db_badge)
        h1.addWidget(self.btn_find_protein)
        tc.addLayout(h1)

        # Inline Find Protein bar (with live ghost-text typo & synonym hints)
        self.find_bar_wrap = QWidget()
        fb_lay = QVBoxLayout(self.find_bar_wrap)
        fb_lay.setContentsMargins(0, 4, 0, 4)
        fb_lay.setSpacing(3)
        fb_row = QHBoxLayout()
        self.find_prot_edit = QLineEdit()
        self.find_prot_edit.setPlaceholderText("Enter protein name or WP_ ID to search in this genome...")
        self.find_prot_edit.textChanged.connect(self._on_find_protein_changed)
        self.find_prot_edit.returnPressed.connect(self._run_inline_protein_search)
        btn_go_find = QPushButton("Search")
        btn_go_find.setProperty("class", "SuccessBtn")
        btn_go_find.clicked.connect(self._run_inline_protein_search)
        fb_row.addWidget(self.find_prot_edit, 1)
        fb_row.addWidget(btn_go_find)
        self.find_ghost_lbl = QLabel("")
        self.find_ghost_lbl.setStyleSheet("color: #64748B; font-style: italic; font-size: 11px;")
        fb_lay.addLayout(fb_row)
        fb_lay.addWidget(self.find_ghost_lbl)
        self.find_bar_wrap.setVisible(False)
        tc.addWidget(self.find_bar_wrap)

        self.gi_meta_lbl = QLabel("Accession: - | TaxID: - | Level: - | Accessed: -")
        self.gi_meta_lbl.setProperty("class", "MutedText")
        self.gi_meta_lbl.setWordWrap(True)
        tc.addWidget(self.gi_meta_lbl)

        # Download Format Selector Row
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(6)
        self.chk_fmt_gen = QCheckBox("Genome"); self.chk_fmt_gen.setChecked(True)
        self.chk_fmt_prot = QCheckBox("Protein"); self.chk_fmt_prot.setChecked(True)
        self.chk_fmt_cds = QCheckBox("CDS")
        self.chk_fmt_rna = QCheckBox("RNA")
        self.chk_fmt_gff = QCheckBox("GFF3"); self.chk_fmt_gff.setChecked(True)
        self.chk_fmt_gbff = QCheckBox("GBFF")
        self.btn_dl_formats = QPushButton("Download Formats")
        self.btn_dl_formats.setProperty("class", "SecondaryBtn")
        self.btn_dl_formats.clicked.connect(self._download_selected_formats)
        for w in (self.chk_fmt_gen, self.chk_fmt_prot, self.chk_fmt_cds, self.chk_fmt_rna, self.chk_fmt_gff, self.chk_fmt_gbff):
            fmt_row.addWidget(w)
        fmt_row.addStretch()
        fmt_row.addWidget(self.btn_dl_formats)
        tc.addLayout(fmt_row)

        # Clickable Colored Protein Chips
        tc.addWidget(QLabel("Matched & Associated Proteins (colored by 4-step confidence — click to inspect):"))
        self.chips_wrap = QWidget()
        self.chips_grid = QGridLayout(self.chips_wrap)
        self.chips_grid.setContentsMargins(0, 2, 0, 2)
        self.chips_grid.setSpacing(5)
        tc.addWidget(self.chips_wrap)
        lay.addWidget(top_card)

        # Scrollable Sub-Tabs: Code Preview | seq-report | CDS / RNA | GFF3
        self.gi_tabs = QTabWidget()

        # Code Preview Tab (chunked 500 lines / 50 KB safe reader)
        code_w = QWidget()
        cw_lay = QVBoxLayout(code_w)
        cw_lay.setSpacing(6)
        c_bar = QHBoxLayout()
        self.code_file_combo = QComboBox()
        self.code_file_combo.currentIndexChanged.connect(self._load_selected_code_file)
        self.btn_load_more = QPushButton("Load Next 500 Lines")
        self.btn_load_more.setProperty("class", "SecondaryBtn")
        self.btn_load_more.clicked.connect(self._load_more_code)
        btn_open_folder = QPushButton("Show in Folder")
        btn_open_folder.setProperty("class", "LinkBtn")
        btn_open_folder.clicked.connect(self._open_selected_genome_folder)
        c_bar.addWidget(self.code_file_combo, 1)
        c_bar.addWidget(self.btn_load_more)
        c_bar.addWidget(btn_open_folder)
        cw_lay.addLayout(c_bar)

        self.code_preview = QTextEdit()
        self.code_preview.setReadOnly(True)
        self.code_preview.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 11px;")
        self.code_preview.setMinimumHeight(210)
        cw_lay.addWidget(self.code_preview, 1)
        self.gi_tabs.addTab(code_w, "Code Preview")

        # seq-report Tab
        self.seq_report_table = QTableWidget(0, 5)
        self.seq_report_table.setHorizontalHeaderLabels(["Accession", "Molecule", "Role", "Length", "GC %"])
        self.seq_report_table.verticalHeader().setVisible(False)
        self.seq_report_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.gi_tabs.addTab(self.seq_report_table, "seq-report")

        # GFF3 Features Tab
        self.gff_table = QTableWidget(0, 6)
        self.gff_table.setHorizontalHeaderLabels(["Type", "Start", "End", "Strand", "Gene / Locus", "Product"])
        self.gff_table.verticalHeader().setVisible(False)
        self.gff_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.gi_tabs.addTab(self.gff_table, "GFF3 / CDS / RNA")

        lay.addWidget(self.gi_tabs, 1)
        scroll.setWidget(body)
        return scroll

    def _build_protein_inspector(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(6, 0, 6, 6)
        lay.setSpacing(8)

        card = QFrame()
        card.setProperty("class", "Card")
        c = QVBoxLayout(card)
        c.setSpacing(6)

        h = QHBoxLayout()
        self.pi_title = QLabel("Protein Details")
        self.pi_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #F8FAFC;")
        self.pi_hyp_badge = QLabel("ANNOTATED")
        self.pi_hyp_badge.setProperty("class", "BadgePill")
        btn_back_gen = QPushButton("← Genome View")
        btn_back_gen.setProperty("class", "SecondaryBtn")
        btn_back_gen.clicked.connect(lambda: self.inspector_stack.setCurrentIndex(0))
        h.addWidget(self.pi_title, 1)
        h.addWidget(self.pi_hyp_badge)
        h.addWidget(btn_back_gen)
        c.addLayout(h)

        self.pi_meta = QLabel("WP_ Accession: - | Gene: - | Length: - | Analysis: -")
        self.pi_meta.setProperty("class", "MutedText")
        self.pi_meta.setWordWrap(True)
        c.addWidget(self.pi_meta)

        self.pi_analysis_lbl = QLabel("4-Step Analysis Evidence: -")
        self.pi_analysis_lbl.setWordWrap(True)
        c.addWidget(self.pi_analysis_lbl)

        btn_row = QHBoxLayout()
        self.btn_pi_dl_wp = QPushButton("Download WP_ Protein & Coding DNA (.faa + .fna)")
        self.btn_pi_dl_wp.setProperty("class", "SuccessBtn")
        self.btn_pi_dl_wp.clicked.connect(self._download_inspected_protein)
        btn_row.addWidget(self.btn_pi_dl_wp)
        btn_row.addStretch()
        c.addLayout(btn_row)
        lay.addWidget(card)

        # Operon / Genomic Context (±2 neighbors from GFF3)
        lay.addWidget(QLabel("Genomic Context (±2 Neighboring Genes from GFF3):"))
        self.neighbors_table = QTableWidget(0, 5)
        self.neighbors_table.setHorizontalHeaderLabels(["Target", "Strand", "Coords", "Gene / Locus", "Product"])
        self.neighbors_table.verticalHeader().setVisible(False)
        self.neighbors_table.setMaximumHeight(140)
        self.neighbors_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.neighbors_table)

        lay.addWidget(QLabel("Sequence / Header Preview:"))
        self.pi_seq_preview = QTextEdit()
        self.pi_seq_preview.setReadOnly(True)
        self.pi_seq_preview.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 11px;")
        self.pi_seq_preview.setMinimumHeight(150)
        lay.addWidget(self.pi_seq_preview, 1)

        scroll.setWidget(body)
        return scroll

    # ---------------- Data Refresh & Selection ----------------
    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            self.genome_table.setRowCount(0)
            self.protein_table.setRowCount(0)
            return

        db_src = self.db_combo.currentText()
        self._assemblies = self.ctx.repo.list_assemblies(pid, db_source=db_src)
        self.lbl_gen_hdr.setText(f"{db_src} Genomes ({len(self._assemblies)})")

        self.genome_table.blockSignals(True)
        self.genome_table.setRowCount(len(self._assemblies))
        for i, asm in enumerate(self._assemblies):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Checked if self.chk_gen_all.isChecked() else Qt.Unchecked)
            chk.setData(Qt.UserRole, asm.id)
            self.genome_table.setItem(i, 0, chk)
            self.genome_table.setItem(i, 1, QTableWidgetItem(asm.primary_accession))
            self.genome_table.setItem(i, 2, QTableWidgetItem(asm.organism_name or asm.primary_accession))
            an = QTableWidgetItem(asm.analysis_status.value)
            if asm.analysis_status == AnalysisStatus.COMPLETED:
                an.setForeground(QColor("#34D399"))
            elif asm.analysis_status == AnalysisStatus.FAILED:
                an.setForeground(QColor("#F87171"))
            self.genome_table.setItem(i, 3, an)
        self.genome_table.blockSignals(False)

        if self._assemblies:
            row_to_keep = 0
            if self._selected_asm:
                for idx, a in enumerate(self._assemblies):
                    if a.id == self._selected_asm.id:
                        row_to_keep = idx
                        break
            self.genome_table.selectRow(row_to_keep)
            self._inspect_genome(self._assemblies[row_to_keep])
        else:
            self._selected_asm = None
            self.protein_table.setRowCount(0)
            self.lbl_prot_hdr.setText("Proteins (0)")
            self.gi_title.setText(f"No genomes in {db_src}")
            self.gi_meta_lbl.setText("Click '+ Add New (Search)' or 'Add Existing Files' to populate this database.")
            self.code_preview.clear()

    def _toggle_all_genomes(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for r in range(self.genome_table.rowCount()):
            it = self.genome_table.item(r, 0)
            if it is not None:
                it.setCheckState(state)

    def _checked_assemblies(self) -> List[Assembly]:
        checked: List[Assembly] = []
        for r in range(self.genome_table.rowCount()):
            it = self.genome_table.item(r, 0)
            if it is not None and it.checkState() == Qt.Checked and r < len(self._assemblies):
                checked.append(self._assemblies[r])
        if not checked and self._selected_asm is not None:
            checked = [self._selected_asm]
        return checked

    def _on_genome_selected(self, row: int, *_args) -> None:
        if 0 <= row < len(self._assemblies):
            self._inspect_genome(self._assemblies[row])

    def _inspect_genome(self, asm: Assembly) -> None:
        self._selected_asm = asm
        self.inspector_stack.setCurrentIndex(0)
        pid = self.ctx.project_service.active_project_id
        if not pid or asm.id is None:
            return

        # Populate middle pane with linked proteins for THIS genome only
        self._proteins = self.ctx.repo.list_proteins(pid, assembly_id=asm.id)
        matches = self.ctx.repo.list_protein_matches(pid, assembly_ids=[asm.id])
        match_by_acc: Dict[str, ProteinMatch] = {m.protein_accession: m for m in matches}

        self.lbl_prot_hdr.setText(f"Linked Proteins ({len(self._proteins)})")
        self.protein_table.blockSignals(True)
        self.protein_table.setRowCount(len(self._proteins))
        for i, p in enumerate(self._proteins):
            self.protein_table.setItem(i, 0, QTableWidgetItem(p.wp_accession or p.protein_accession))
            self.protein_table.setItem(i, 1, QTableWidgetItem(p.protein_name))
            self.protein_table.setItem(i, 2, QTableWidgetItem(p.gene_name or "-"))
            m = match_by_acc.get(p.protein_accession)
            if p.is_hypothetical and m:
                badge_txt = f"HYP→{m.confidence.value}"
                col = "#C084FC"
            elif m:
                badge_txt = m.confidence.value
                col = "#34D399" if m.confidence in (MatchConfidence.CONFIRMED, MatchConfidence.HIGH_CONFIDENCE) else "#FBBF24"
            elif p.is_hypothetical:
                badge_txt = "Hypothetical"
                col = "#94A3B8"
            else:
                badge_txt = "Annotated"
                col = "#64748B"
            t_item = QTableWidgetItem(badge_txt)
            t_item.setForeground(QColor(col))
            self.protein_table.setItem(i, 3, t_item)
        self.protein_table.blockSignals(False)
        self._filter_protein_table()

        # Populate Genome Inspector header & DB-isolated accession details
        db_acc = asm.refseq_accession if asm.db_source == "RefSeq" else (asm.genbank_accession if asm.db_source == "GenBank" else asm.primary_accession)
        self.gi_title.setText(asm.organism_name or asm.primary_accession)
        self.gi_db_badge.setText(f"{asm.db_source} · {db_acc or asm.primary_accession}")
        self.gi_meta_lbl.setText(
            f"Accession: {db_acc or asm.primary_accession}  |  TaxID: {asm.taxonomy_id or '-'}  |  "
            f"Level: {asm.assembly_level or '-'}  |  Size: {asm.genome_size or 0:,} bp  |  "
            f"Accessed: {(asm.accessed_at or '-')[:19].replace('T', ' ')}"
        )

        # Populate Clickable Colored Protein Chips
        while self.chips_grid.count():
            child = self.chips_grid.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        valid_matches = [m for m in matches if m.protein_accession != "ANALYSIS_FAILED"]
        if not valid_matches:
            empty_lbl = QLabel("No analyzed protein matches yet. Click 'Analyze' or 'Find Protein' above.")
            empty_lbl.setProperty("class", "MutedText")
            self.chips_grid.addWidget(empty_lbl, 0, 0)
        else:
            for idx, m in enumerate(valid_matches[:24]):
                label = f"{m.family_name}: {m.wp_accession or m.protein_accession}"
                if m.is_hypothetical:
                    label = f"HYP · {label}"
                chip = QPushButton(label)
                chip.setCursor(Qt.PointingHandCursor)
                if m.is_hypothetical and m.confidence in (MatchConfidence.CONFIRMED, MatchConfidence.HIGH_CONFIDENCE):
                    style = "background-color: #3B0764; color: #E9D5FF; border: 1px solid #A855F7;"
                else:
                    style = CONFIDENCE_CHIP_STYLE.get(m.confidence, CONFIDENCE_CHIP_STYLE[MatchConfidence.NO_MATCH])
                chip.setStyleSheet(f"{style} border-radius: 11px; padding: 3px 9px; font-size: 11px; font-weight: 600;")
                chip.setToolTip(f"{m.protein_name} ({m.confidence.value} via {m.match_method.value})")
                chip.clicked.connect(lambda _=False, acc=m.protein_accession: self._jump_to_protein_by_acc(acc))
                self.chips_grid.addWidget(chip, idx // 3, idx % 3)

        # Populate Code Preview file picker + seq-report + GFF3
        self.code_file_combo.blockSignals(True)
        self.code_file_combo.clear()
        seq_rep_path: Optional[Path] = None
        gff_path: Optional[Path] = None
        if asm.local_dir and Path(asm.local_dir).exists():
            for p in sorted(Path(asm.local_dir).iterdir()):
                if p.is_file() and not p.name.endswith(".zip"):
                    self.code_file_combo.addItem(f"{p.name} ({p.stat().st_size // 1024} KB)", str(p))
                    low = p.name.lower()
                    if low == "sequence_report.jsonl":
                        seq_rep_path = p
                    elif low.endswith((".gff", ".gff3")):
                        gff_path = p
        self.code_file_combo.blockSignals(False)
        self._load_selected_code_file()

        # seq-report table
        seq_rows = parse_seq_report_jsonl(seq_rep_path) if seq_rep_path else []
        self.seq_report_table.setRowCount(len(seq_rows))
        for i, r in enumerate(seq_rows):
            for j, k in enumerate(["accession", "chr_name", "role", "length", "gc_percent"]):
                self.seq_report_table.setItem(i, j, QTableWidgetItem(str(r.get(k) or "")))

        # GFF3 table
        gff_rows = parse_gff3_features(gff_path, limit=300) if gff_path else []
        self.gff_table.setRowCount(len(gff_rows))
        for i, r in enumerate(gff_rows):
            vals = [r["type"], r["start"], r["end"], r["strand"], r["gene"] or r["locus_tag"], r["product"]]
            for j, v in enumerate(vals):
                self.gff_table.setItem(i, j, QTableWidgetItem(v))

    def _load_selected_code_file(self) -> None:
        fpath = self.code_file_combo.currentData()
        if not fpath:
            self._preview_file = None
            self.code_preview.setPlainText("No downloaded files on disk yet. Select formats above and click 'Download Formats'.")
            self.btn_load_more.setEnabled(False)
            return
        self._preview_file = Path(fpath)
        text, has_more, next_line = read_file_preview(self._preview_file, start_line=0, max_lines=500, max_bytes=51200)
        self._preview_next_line = next_line
        self.code_preview.setPlainText(text)
        self.btn_load_more.setEnabled(has_more)

    def _load_more_code(self) -> None:
        if not self._preview_file:
            return
        text, has_more, next_line = read_file_preview(
            self._preview_file, start_line=self._preview_next_line, max_lines=500, max_bytes=51200
        )
        self._preview_next_line = next_line
        self.code_preview.append(text)
        self.btn_load_more.setEnabled(has_more)

    def _open_selected_genome_folder(self) -> None:
        if self._selected_asm and self._selected_asm.local_dir:
            reveal_in_file_manager(self._selected_asm.local_dir)

    def _filter_protein_table(self) -> None:
        q = self.prot_filter_edit.text().strip().lower()
        for r in range(self.protein_table.rowCount()):
            txt = " ".join(
                (self.protein_table.item(r, c).text() if self.protein_table.item(r, c) else "") for c in range(4)
            ).lower()
            self.protein_table.setRowHidden(r, bool(q) and q not in txt)

    def _jump_to_protein_by_acc(self, acc: str) -> None:
        for idx, p in enumerate(self._proteins):
            if p.protein_accession == acc or p.wp_accession == acc:
                self.protein_table.selectRow(idx)
                self._inspect_protein(p)
                return

    def _on_protein_selected(self, row: int, *_args) -> None:
        if 0 <= row < len(self._proteins):
            self._inspect_protein(self._proteins[row])

    def _inspect_protein(self, prot: Protein) -> None:
        self._selected_prot = prot
        self.inspector_stack.setCurrentIndex(1)
        pid = self.ctx.project_service.active_project_id
        matches = self.ctx.repo.list_protein_matches(pid, assembly_ids=[prot.assembly_id]) if pid else []
        hit = next((m for m in matches if m.protein_accession == prot.protein_accession), None)

        self.pi_title.setText(prot.protein_name or prot.protein_accession)
        if prot.is_hypothetical:
            self.pi_hyp_badge.setText("HYPOTHETICAL PROTEIN")
            self.pi_hyp_badge.setStyleSheet("background-color: #3B0764; color: #E9D5FF; border: 1px solid #A855F7; border-radius: 6px; padding: 3px 8px; font-weight: 700;")
        else:
            self.pi_hyp_badge.setText(hit.confidence.value if hit else "ANNOTATED")
            self.pi_hyp_badge.setStyleSheet("")
            self.pi_hyp_badge.setProperty("class", "BadgePill")
            self.pi_hyp_badge.style().unpolish(self.pi_hyp_badge)
            self.pi_hyp_badge.style().polish(self.pi_hyp_badge)

        self.pi_meta.setText(
            f"WP_ Accession: {prot.wp_accession or '-'}  |  Protein ID: {prot.protein_accession}  |  "
            f"Gene: {prot.gene_name or '-'}  |  Locus: {prot.locus_tag or '-'}  |  Length: {prot.length} aa"
        )
        if hit:
            self.pi_analysis_lbl.setText(
                f"4-Step Analysis: {hit.confidence.value} ({hit.match_method.value}) — Family: {hit.family_name} | "
                f"Id: {hit.identity or '-'}% | Cov: {hit.coverage or '-'}% | E: {hit.evalue or '-'} | {hit.notes}"
            )
        else:
            self.pi_analysis_lbl.setText(
                "4-Step Analysis: Not yet matched to a target family. Run 'Analyze' to evaluate Annotation / BLASTp / HMMER."
            )

        # Operon / ±2 genomic context from GFF3
        gff_path: Optional[Path] = None
        if self._selected_asm and self._selected_asm.local_dir and Path(self._selected_asm.local_dir).exists():
            for p in Path(self._selected_asm.local_dir).iterdir():
                if p.is_file() and p.name.lower().endswith((".gff", ".gff3")):
                    gff_path = p
                    break
        neighbors = get_genomic_neighbors(gff_path, prot.wp_accession or prot.protein_accession, prot.locus_tag, window=2) if gff_path else []
        self.neighbors_table.setRowCount(len(neighbors))
        for i, n in enumerate(neighbors):
            vals = ["★ THIS" if n["is_target"] == "YES" else "", n["strand"], f"{n['start']}..{n['end']}", n["gene"] or n["locus_tag"], n["product"]]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if n["is_target"] == "YES":
                    it.setForeground(QColor("#34D399"))
                self.neighbors_table.setItem(i, j, it)

        # Extract exact sequence snippet from local FASTA file
        seq_txt = f">{prot.wp_accession or prot.protein_accession} {prot.description}\n(Sequence file not available on disk)"
        if prot.sequence_file and Path(prot.sequence_file).is_file():
            from app.analysis.fasta_parser import iter_fasta_records
            target_ids = {prot.protein_accession, prot.wp_accession or ""}
            for rec_id, desc, seq in iter_fasta_records(Path(prot.sequence_file)):
                if rec_id in target_ids or (prot.wp_accession and prot.wp_accession in rec_id):
                    wrapped = "\n".join(seq[i:i + 70] for i in range(0, len(seq), 70))
                    seq_txt = f">{desc}\n{wrapped}"
                    break
        self.pi_seq_preview.setPlainText(seq_txt)

    # ---------------- Actions: Find Protein, Download Formats, Analyze, Import Existing, Create Table ----------------
    def focus_find_protein(self) -> None:
        self.find_bar_wrap.setVisible(True)
        self.find_prot_edit.setFocus()

    def _toggle_find_protein_bar(self) -> None:
        vis = not self.find_bar_wrap.isVisible()
        self.find_bar_wrap.setVisible(vis)
        if vis:
            self.find_prot_edit.setFocus()

    def _on_find_protein_changed(self, text: str) -> None:
        # Never mutates self.find_prot_edit; displays faded ghost-text typo & alias hint
        sug = self.ctx.protein_dictionary.suggest(text)
        self.find_ghost_lbl.setText(sug.ghost_hint)
        self.prot_filter_edit.setText(text)

    def _run_inline_protein_search(self) -> None:
        q = self.find_prot_edit.text().strip()
        if not q or not self._selected_asm or self._selected_asm.id is None:
            return
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        from app.domain.models.entities import ProteinFamily
        syns = self.ctx.protein_dictionary.get_synonyms(q)
        fam = self.ctx.repo.upsert_protein_family(ProteinFamily(project_id=pid, name=q, synonyms=syns))
        self._execute_analysis([self._selected_asm.id], [fam.id], enable_annot=True, enable_blast=False, enable_hmmer=False, auto_dl=True)

    def _download_selected_formats(self) -> None:
        if self._busy or not self._selected_asm:
            return
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        inc: List[str] = ["SEQUENCE_REPORT"]
        if self.chk_fmt_gen.isChecked(): inc.append("GENOME_FASTA")
        if self.chk_fmt_prot.isChecked(): inc.append("PROT_FASTA")
        if self.chk_fmt_cds.isChecked(): inc.append("CDS_FASTA")
        if self.chk_fmt_rna.isChecked(): inc.append("RNA_FASTA")
        if self.chk_fmt_gff.isChecked(): inc.append("GENOME_GFF")
        if self.chk_fmt_gbff.isChecked(): inc.append("GENOME_GBFF")

        self._busy = True
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_lbl.setText(f"Downloading formats for {self._selected_asm.primary_accession}...")
        asm = self._selected_asm

        def done(_files):
            self._busy = False
            self.progress.setRange(0, 100)
            self.progress.setVisible(False)
            self.status_lbl.setText(f"Downloaded selected formats for {asm.primary_accession}.")
            self.ctx.refresh_protein_dictionary()
            self.refresh()
            self.files_updated.emit()

        def err(msg):
            self._busy = False
            self.progress.setRange(0, 100)
            self.progress.setVisible(False)
            self.status_lbl.setText(f"Download failed: {msg}")
            QMessageBox.critical(self, "Download Failed", msg)

        run_in_qthread(self, lambda _p: self.ctx.workflow_service.download_assembly_formats(pid, asm, inc), done, err)

    def _download_inspected_protein(self) -> None:
        if self._busy or not self._selected_prot:
            return
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        prot = self._selected_prot
        item = {
            "wp_accession": prot.wp_accession or "",
            "protein_accession": prot.protein_accession,
            "assembly_accession": prot.assembly_accession,
            "assembly_id": str(prot.assembly_id),
        }
        self._busy = True
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_lbl.setText(f"Fetching {prot.wp_accession or prot.protein_accession} from NCBI...")

        def done(res):
            self._busy = False
            self.progress.setRange(0, 100)
            self.progress.setVisible(False)
            self.files_updated.emit()
            if res["succeeded"] > 0:
                first_dir = res["saved_dirs"][0]
                box = QMessageBox(self)
                box.setWindowTitle("WP_ Downloaded")
                box.setText(f"Saved protein FASTA & coding DNA to:\n{first_dir}")
                b_open = box.addButton("Show in Folder", QMessageBox.ActionRole)
                box.addButton(QMessageBox.Ok)
                box.exec()
                if box.clickedButton() == b_open:
                    reveal_in_file_manager(first_dir)
            else:
                QMessageBox.warning(self, "Failed", "\n".join(res.get("errors", [])))

        def err(msg):
            self._busy = False
            self.progress.setRange(0, 100)
            self.progress.setVisible(False)
            QMessageBox.critical(self, "Download Error", msg)

        run_in_qthread(self, lambda _p: self.ctx.workflow_service.download_selected_wp_proteins(pid, [item], False), done, err)

    def _import_existing_files(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Add Existing Bioinformatics Files",
            "",
            "Bioinformatics Files (*.fna *.faa *.fasta *.fa *.gff *.gff3 *.gbff *.gz *.txt);;All Files (*)",
        )
        if not files:
            return
        imported = 0
        errors: List[str] = []
        for f in files:
            try:
                self.ctx.organism_service.import_existing_local_file(pid, Path(f), Path(self.ctx.config.downloads_dir))
                imported += 1
            except Exception as exc:
                errors.append(f"{Path(f).name}: {exc}")

        self.db_combo.setCurrentText("Local")
        self.ctx.refresh_protein_dictionary()
        self.refresh()
        self.files_updated.emit()
        msg = f"Imported {imported} file(s) into Local Imports."
        if errors:
            msg += "\n\nRejected invalid files:\n• " + "\n• ".join(errors)
        QMessageBox.information(self, "Import Complete", msg)

    def _run_analyze_dialog(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        targets = self._checked_assemblies()
        if not targets:
            QMessageBox.information(self, "Select Genomes", "Check at least one genome (or click 'All') to analyze.")
            return
        dlg = ProteinSearchDialog(self.ctx, pid, targets, self)
        if dlg.exec() != QDialog.Accepted or dlg.search_request is None:
            return
        req = dlg.search_request
        self._execute_analysis(
            [a.id for a in targets if a.id is not None],
            [f.id for f in req.families if f.id is not None],
            enable_annot=req.enable_annotation,
            enable_blast=req.enable_blastp,
            enable_hmmer=req.enable_hmmer,
            auto_dl=req.auto_download_missing,
        )

    def _execute_analysis(
        self,
        asm_ids: List[int],
        fam_ids: List[int],
        enable_annot: bool,
        enable_blast: bool,
        enable_hmmer: bool,
        auto_dl: bool,
    ) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid or self._busy:
            return
        self._busy = True
        self.progress.setVisible(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status_lbl.setText(f"Analyzing {len(asm_ids)} genome(s)...")

        def work(emit_prog):
            return self.ctx.workflow_service.run_protein_analysis(
                project_id=pid,
                enable_annotation=enable_annot,
                enable_blastp=enable_blast,
                enable_hmmer=enable_hmmer,
                incremental=False,
                assembly_ids=asm_ids,
                family_ids=fam_ids,
                auto_download_missing=auto_dl,
                on_progress=emit_prog,
            )

        def done(run):
            self._busy = False
            self.progress.setVisible(False)
            self.status_lbl.setText(
                f"Analysis finished ({run.status.value}): {run.completed_assemblies}/{run.total_assemblies} ok, {run.failed_assemblies} failed."
            )
            self.ctx.refresh_protein_dictionary()
            self.refresh()
            self.files_updated.emit()
            if run.failed_assemblies > 0:
                QMessageBox.warning(self, "Analysis Issues", run.error_message or "Some assemblies failed. Check Logs.")

        def err(msg):
            self._busy = False
            self.progress.setVisible(False)
            self.status_lbl.setText(f"Analysis error: {msg}")
            QMessageBox.critical(self, "Analysis Failed", msg)

        run_in_qthread(
            self,
            work,
            done,
            err,
            on_progress=lambda pct, msg: (self.progress.setValue(int(pct)), self.status_lbl.setText(msg)),
        )

    def _remove_checked_genomes(self) -> None:
        targets = self._checked_assemblies()
        if not targets:
            return
        if QMessageBox.question(self, "Remove Genomes", f"Remove {len(targets)} genome(s) from this project?") == QMessageBox.Yes:
            for a in targets:
                if a.id is not None:
                    self.ctx.repo.delete_assembly(a.id)
            self._selected_asm = None
            self.refresh()
            self.files_updated.emit()

    def _open_table_builder(self) -> None:
        ids = [a.id for a in self._checked_assemblies() if a.id is not None]
        self.create_table_requested.emit(ids)
