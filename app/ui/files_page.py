from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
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
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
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
from app.domain.models.entities import AnalysisStatus, Assembly, MatchConfidence, Protein, ProteinFamily, ProteinMatch
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.ui.dialogs.protein_search_dialog import ProteinSearchDialog
from app.ui.qt_worker import run_in_qthread
from app.ui.theme_helpers import theme_color
from app.ui.widgets.ghost_input import GhostLineEdit


def _chip_class_for_match(m: ProteinMatch) -> str:
    if m.is_hypothetical and m.confidence in (MatchConfidence.CONFIRMED, MatchConfidence.HIGH_CONFIDENCE):
        return "ChipHyp"
    mapping = {
        MatchConfidence.CONFIRMED: "ChipConfirmed",
        MatchConfidence.HIGH_CONFIDENCE: "ChipHigh",
        MatchConfidence.POSSIBLE: "ChipAnnot",
        MatchConfidence.ANNOTATION_ONLY: "ChipAnnot",
        MatchConfidence.ANALYSIS_FAILED: "ChipFailed",
    }
    return mapping.get(m.confidence, "ChipNeutral")


SHORT_CONF_LABELS = {
    MatchConfidence.CONFIRMED: "Confirmed",
    MatchConfidence.HIGH_CONFIDENCE: "High",
    MatchConfidence.POSSIBLE: "Possible",
    MatchConfidence.ANNOTATION_ONLY: "Annot",
    MatchConfidence.ANALYSIS_FAILED: "Failed",
    MatchConfidence.NO_MATCH: "-",
}


class ProteinTableModel(QAbstractTableModel):
    """Virtual table model backed by lightweight SQLite dicts — renders 10,000+ rows smoothly."""

    HEADERS = ["WP_ / ID", "Protein Name", "Gene", "Status"]

    def __init__(self, theme_getter, parent=None) -> None:
        super().__init__(parent)
        self._get_theme = theme_getter
        # (dict_row, short_status, full_status, color_role, is_matched, search_blob)
        self._rows: List[Tuple[Dict[str, Any], str, str, str, bool, str]] = []

    def set_data(self, protein_rows: List[Dict[str, Any]], match_by_acc: Dict[str, ProteinMatch]) -> None:
        self.beginResetModel()
        prepared: List[Tuple[Dict[str, Any], str, str, str, bool, str]] = []
        for p in protein_rows:
            p_acc = p.get("protein_accession") or ""
            wp_acc = p.get("wp_accession") or ""
            p_name = p.get("protein_name") or ""
            gene = p.get("gene_name") or ""
            is_hyp = bool(p.get("is_hypothetical"))
            m = match_by_acc.get(p_acc)
            is_matched = m is not None and m.protein_accession != "ANALYSIS_FAILED"

            if is_hyp and is_matched and m is not None:
                short_st = f"Hyp→{SHORT_CONF_LABELS.get(m.confidence, 'Hit')}"
                full_st = f"Hypothetical → {m.confidence.value} ({m.family_name})"
                role = "purple"
            elif is_matched and m is not None:
                short_st = SHORT_CONF_LABELS.get(m.confidence, m.confidence.value)
                full_st = f"{m.confidence.value} ({m.family_name} via {m.match_method.value})"
                role = "success" if m.confidence in (MatchConfidence.CONFIRMED, MatchConfidence.HIGH_CONFIDENCE) else "warning"
            elif is_hyp:
                short_st = "Hyp"
                full_st = "Hypothetical protein"
                role = "muted"
            else:
                short_st = "OK"
                full_st = "Annotated protein"
                role = "muted"

            acc_str = wp_acc or p_acc
            blob = f"{acc_str} {p_acc} {p_name} {gene} {short_st} {full_st}".lower()
            prepared.append((p, short_st, full_st, role, is_matched, blob))

        prepared.sort(key=lambda t: (0 if t[4] else 1))
        self._rows = prepared
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else 4

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole) -> Any:
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < 4:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        p, short_st, full_st, color_role, _matched, _blob = self._rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return p.get("wp_accession") or p.get("protein_accession") or ""
            if col == 1:
                return p.get("protein_name") or ""
            if col == 2:
                return p.get("gene_name") or "-"
            if col == 3:
                return short_st
        elif role == Qt.ForegroundRole and col == 3:
            return theme_color(self._get_theme(), color_role)
        elif role == Qt.ToolTipRole:
            acc = p.get("wp_accession") or p.get("protein_accession") or ""
            return f"{acc} — {p.get('protein_name') or ''}\n{full_st}"
        return None

    def protein_at(self, row: int) -> Optional[Protein]:
        if 0 <= row < len(self._rows):
            r = self._rows[row][0]
            return Protein(
                id=r.get("id"),
                project_id=r["project_id"],
                assembly_id=r["assembly_id"],
                protein_accession=r["protein_accession"],
                wp_accession=r.get("wp_accession"),
                protein_name=r.get("protein_name") or "",
                description=r.get("description") or "",
                gene_name=r.get("gene_name"),
                locus_tag=r.get("locus_tag"),
                length=int(r.get("length") or 0),
                is_hypothetical=bool(r.get("is_hypothetical")),
                sequence_file=r.get("sequence_file"),
                organism_name=r.get("organism_name") or "",
                assembly_accession=r.get("assembly_accession") or "",
            )
        return None

    def row_meta(self, row: int) -> Tuple[bool, str]:
        _, _, _, _, is_matched, blob = self._rows[row]
        return is_matched, blob


class ProteinFilterProxyModel(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._query = ""
        self._matched_only = False

    def set_filter_query(self, query: str) -> None:
        q = query.strip().lower()
        if q != self._query:
            self._query = q
            self.invalidateFilter()

    def set_matched_only(self, enabled: bool) -> None:
        if enabled != self._matched_only:
            self._matched_only = enabled
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, ProteinTableModel):
            return True
        is_matched, blob = model.row_meta(source_row)
        if self._matched_only and not is_matched:
            return False
        if self._query and self._query not in blob:
            return False
        return True


def _sort_preview_files(files: List[Path]) -> List[Path]:
    """Place human-readable FASTA files first and minified JSONL/metadata last."""
    def rank(p: Path) -> Tuple[int, str]:
        low = p.name.lower()
        if low.endswith(".faa"):
            return (0, low)
        if low.endswith(".fna") and "cds" not in low and "rna" not in low:
            return (1, low)
        if low.endswith(".fna"):
            return (2, low)
        if low.endswith((".gff", ".gff3")):
            return (3, low)
        if low.endswith(".gbff"):
            return (4, low)
        return (5, low)
    return sorted(files, key=rank)


class FilesPage(QWidget):
    files_updated = Signal()
    add_new_requested = Signal()
    create_table_requested = Signal(list)

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._assemblies: List[Assembly] = []
        self._selected_asm: Optional[Assembly] = None
        self._selected_prot: Optional[Protein] = None
        self._preview_file: Optional[Path] = None
        self._preview_next_line: int = 0
        self._seq_report_path: Optional[Path] = None
        self._gff_path: Optional[Path] = None
        self._seq_report_loaded = False
        self._gff_loaded = False
        self._busy = False

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self._apply_debounced_filter)
        self._pending_filter_text = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(8)

        # ---- Top Toolbar ----
        top = QHBoxLayout()
        top.setSpacing(6)

        db_lbl = QLabel("Database:")
        db_lbl.setProperty("class", "SectionAccent")
        self.db_combo = QComboBox()
        self.db_combo.addItems(["RefSeq", "GenBank", "Local"])
        self.db_combo.setMinimumWidth(96)
        self.db_combo.setCurrentText(ctx.config.default_database if ctx.config.default_database in ("RefSeq", "GenBank") else "RefSeq")
        self.db_combo.currentTextChanged.connect(self.refresh)

        self.btn_add_new = QPushButton("+ Add New (Search)")
        self.btn_add_new.clicked.connect(self.add_new_requested.emit)

        self.btn_add_existing = QPushButton("Add Existing Files")
        self.btn_add_existing.setProperty("class", "SecondaryBtn")
        self.btn_add_existing.clicked.connect(self._import_existing_files)

        self.btn_analyze = QPushButton("Analyze")
        self.btn_analyze.setProperty("class", "SuccessBtn")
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

        # Status & progress bar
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

        # ---- 3-Pane Splitter: Genomes | Linked Proteins | Responsive Inspector ----
        splitter = QSplitter(Qt.Horizontal)

        # Pane 1: Genomes
        p_gen = QWidget()
        p_gen.setMinimumWidth(205)
        gl = QVBoxLayout(p_gen)
        gl.setContentsMargins(0, 0, 2, 0)
        gl.setSpacing(6)
        g_hdr = QHBoxLayout()
        self.lbl_gen_hdr = QLabel("Genomes (0)")
        self.lbl_gen_hdr.setProperty("class", "SectionAccent")
        self.chk_gen_all = QCheckBox("All")
        self.chk_gen_all.toggled.connect(self._toggle_all_genomes)
        g_hdr.addWidget(self.lbl_gen_hdr)
        g_hdr.addStretch()
        g_hdr.addWidget(self.chk_gen_all)
        gl.addLayout(g_hdr)

        self.genome_table = QTableWidget(0, 4)
        self.genome_table.setHorizontalHeaderLabels(["", "Accession", "Organism", "Status"])
        self.genome_table.verticalHeader().setVisible(False)
        self.genome_table.verticalHeader().setDefaultSectionSize(25)
        self.genome_table.setAlternatingRowColors(True)
        self.genome_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.genome_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.genome_table.setSelectionMode(QAbstractItemView.SingleSelection)
        g_header = self.genome_table.horizontalHeader()
        g_header.setStretchLastSection(False)
        g_header.setMinimumSectionSize(28)
        for c in range(4):
            g_header.setSectionResizeMode(c, QHeaderView.Interactive)
        g_header.setSectionResizeMode(0, QHeaderView.Fixed)
        self.genome_table.setColumnWidth(0, 28)
        self.genome_table.setColumnWidth(1, 105)
        self.genome_table.setColumnWidth(2, 130)
        self.genome_table.setColumnWidth(3, 72)
        self.genome_table.currentCellChanged.connect(self._on_genome_selected)
        gl.addWidget(self.genome_table, 1)
        splitter.addWidget(p_gen)

        # Pane 2: Virtual QTableView Linked Proteins (guaranteed readable Protein Name column!)
        p_prot = QWidget()
        p_prot.setMinimumWidth(280)
        pl = QVBoxLayout(p_prot)
        pl.setContentsMargins(2, 0, 2, 0)
        pl.setSpacing(6)

        p_hdr = QHBoxLayout()
        self.lbl_prot_hdr = QLabel("Proteins (0)")
        self.lbl_prot_hdr.setProperty("class", "SectionGreen")
        self.chk_matched_only = QCheckBox("Matched only")
        self.chk_matched_only.toggled.connect(self._on_matched_only_toggled)
        p_hdr.addWidget(self.lbl_prot_hdr)
        p_hdr.addStretch()
        p_hdr.addWidget(self.chk_matched_only)
        pl.addLayout(p_hdr)

        self.prot_filter_edit = QLineEdit()
        self.prot_filter_edit.setPlaceholderText("Filter linked proteins or WP_ ID...")
        self.prot_filter_edit.textChanged.connect(self._schedule_filter)
        pl.addWidget(self.prot_filter_edit)

        self.protein_model = ProteinTableModel(lambda: self.ctx.config.theme, self)
        self.protein_proxy = ProteinFilterProxyModel(self)
        self.protein_proxy.setSourceModel(self.protein_model)

        self.protein_view = QTableView()
        self.protein_view.setModel(self.protein_proxy)
        self.protein_view.verticalHeader().setVisible(False)
        self.protein_view.verticalHeader().setDefaultSectionSize(24)
        self.protein_view.setAlternatingRowColors(True)
        self.protein_view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.protein_view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.protein_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.protein_view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)

        p_header = self.protein_view.horizontalHeader()
        p_header.setStretchLastSection(False)
        p_header.setMinimumSectionSize(46)
        for c in range(4):
            p_header.setSectionResizeMode(c, QHeaderView.Interactive)
        self.protein_view.setColumnWidth(0, 108)   # WP_ / ID
        self.protein_view.setColumnWidth(1, 200)   # Protein Name (NEVER squished to '...')
        self.protein_view.setColumnWidth(2, 58)    # Gene
        self.protein_view.setColumnWidth(3, 72)    # Status

        self.protein_view.selectionModel().currentRowChanged.connect(self._on_protein_row_changed)
        pl.addWidget(self.protein_view, 1)
        splitter.addWidget(p_prot)

        # Pane 3: Responsive Smart Inspector (native Qt layouts only — zero custom QLayout crashes!)
        self.inspector_stack = QTabWidget()
        self.inspector_stack.setMinimumWidth(340)
        self.inspector_stack.tabBar().setVisible(False)
        self.genome_inspector = self._build_genome_inspector()
        self.protein_inspector = self._build_protein_inspector()
        self.inspector_stack.addTab(self.genome_inspector, "Genome")
        self.inspector_stack.addTab(self.protein_inspector, "Protein")
        splitter.addWidget(self.inspector_stack)

        splitter.setSizes([240, 410, 480])
        root.addWidget(splitter, 1)
        self.refresh()

    # ---------------- Inspector Builders ----------------
    def _build_genome_inspector(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 0, 8, 6)
        lay.setSpacing(8)

        top_card = QFrame()
        top_card.setProperty("class", "Card")
        tc = QVBoxLayout(top_card)
        tc.setSpacing(7)

        self.gi_title = QLabel("Select a genome")
        self.gi_title.setProperty("class", "InspectorTitle")
        self.gi_title.setWordWrap(True)
        tc.addWidget(self.gi_title)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        self.gi_db_badge = QLabel("RefSeq")
        self.gi_db_badge.setProperty("class", "BadgePill")
        self.btn_find_protein = QPushButton("Find Protein")
        self.btn_find_protein.clicked.connect(self._toggle_find_protein_bar)
        badge_row.addWidget(self.gi_db_badge)
        badge_row.addStretch()
        badge_row.addWidget(self.btn_find_protein)
        tc.addLayout(badge_row)

        # Inline Find Protein bar
        self.find_bar_wrap = QWidget()
        fb_lay = QVBoxLayout(self.find_bar_wrap)
        fb_lay.setContentsMargins(0, 2, 0, 2)
        fb_lay.setSpacing(3)
        fb_row = QHBoxLayout()
        fb_row.setSpacing(6)
        self.find_prot_edit = GhostLineEdit()
        self.find_prot_edit.setPlaceholderText("Protein name or WP_ ID (Tab accepts suggestion)...")
        self.find_prot_edit.textChanged.connect(self._on_find_protein_changed)
        self.find_prot_edit.returnPressed.connect(self._run_inline_protein_search)
        self.btn_go_find = QPushButton("Run Search")
        self.btn_go_find.setProperty("class", "SuccessBtn")
        self.btn_go_find.clicked.connect(self._run_inline_protein_search)
        fb_row.addWidget(self.find_prot_edit, 1)
        fb_row.addWidget(self.btn_go_find)
        self.find_ghost_lbl = QLabel("")
        self.find_ghost_lbl.setProperty("class", "GhostHint")
        self.find_ghost_lbl.setWordWrap(True)
        fb_lay.addLayout(fb_row)
        fb_lay.addWidget(self.find_ghost_lbl)
        self.find_bar_wrap.setVisible(False)
        tc.addWidget(self.find_bar_wrap)

        self.gi_meta_lbl = QLabel("Accession: - | TaxID: - | Level: - | Accessed: -")
        self.gi_meta_lbl.setProperty("class", "MutedText")
        self.gi_meta_lbl.setWordWrap(True)
        tc.addWidget(self.gi_meta_lbl)

        # Compact 2x3 Format Download Grid
        fmt_frame = QFrame()
        fmt_frame.setProperty("class", "MiniStatCard")
        ff_lay = QVBoxLayout(fmt_frame)
        ff_lay.setContentsMargins(6, 5, 6, 5)
        ff_lay.setSpacing(5)

        fmt_grid = QGridLayout()
        fmt_grid.setHorizontalSpacing(10)
        fmt_grid.setVerticalSpacing(4)
        self.chk_fmt_gen = QCheckBox("Genome (.fna)"); self.chk_fmt_gen.setChecked(True)
        self.chk_fmt_prot = QCheckBox("Protein (.faa)"); self.chk_fmt_prot.setChecked(True)
        self.chk_fmt_cds = QCheckBox("CDS (.fna)")
        self.chk_fmt_rna = QCheckBox("RNA (.fna)")
        self.chk_fmt_gff = QCheckBox("GFF3"); self.chk_fmt_gff.setChecked(True)
        self.chk_fmt_gbff = QCheckBox("GBFF")
        for idx, chk in enumerate([self.chk_fmt_gen, self.chk_fmt_prot, self.chk_fmt_cds, self.chk_fmt_rna, self.chk_fmt_gff, self.chk_fmt_gbff]):
            fmt_grid.addWidget(chk, idx // 3, idx % 3)
        ff_lay.addLayout(fmt_grid)

        dl_btn_row = QHBoxLayout()
        self.btn_dl_formats = QPushButton("Download Formats")
        self.btn_dl_formats.setProperty("class", "SecondaryBtn")
        self.btn_dl_formats.clicked.connect(self._download_selected_formats)
        btn_open_folder = QPushButton("Show in Folder")
        btn_open_folder.setProperty("class", "LinkBtn")
        btn_open_folder.clicked.connect(self._open_selected_genome_folder)
        dl_btn_row.addWidget(self.btn_dl_formats)
        dl_btn_row.addStretch()
        dl_btn_row.addWidget(btn_open_folder)
        ff_lay.addLayout(dl_btn_row)
        tc.addWidget(fmt_frame)

        # Safe Native 2-Column Scrollable Chip Grid (ZERO custom QLayout crashes or overflow!)
        chips_hdr = QLabel("Matched Proteins (click tag to inspect):")
        chips_hdr.setProperty("class", "MutedText")
        tc.addWidget(chips_hdr)

        self.chips_scroll = QScrollArea()
        self.chips_scroll.setWidgetResizable(True)
        self.chips_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chips_scroll.setMaximumHeight(110)
        self.chips_scroll.setFrameShape(QFrame.NoFrame)
        self.chips_wrap = QWidget()
        self.chips_grid = QGridLayout(self.chips_wrap)
        self.chips_grid.setContentsMargins(0, 2, 0, 2)
        self.chips_grid.setHorizontalSpacing(6)
        self.chips_grid.setVerticalSpacing(5)
        self.chips_scroll.setWidget(self.chips_wrap)
        tc.addWidget(self.chips_scroll)

        lay.addWidget(top_card)

        # Sub-Tabs: Fast QPlainTextEdit Code Preview | seq-report | GFF3
        self.gi_tabs = QTabWidget()
        self.gi_tabs.currentChanged.connect(self._on_gi_subtab_changed)

        code_w = QWidget()
        cw_lay = QVBoxLayout(code_w)
        cw_lay.setContentsMargins(6, 6, 6, 6)
        cw_lay.setSpacing(6)
        c_bar = QHBoxLayout()
        c_bar.setSpacing(6)
        self.code_file_combo = QComboBox()
        self.code_file_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.code_file_combo.setMinimumContentsLength(10)
        self.code_file_combo.currentIndexChanged.connect(self._load_selected_code_file)
        self.btn_load_more = QPushButton("+300 Lines")
        self.btn_load_more.setProperty("class", "SecondaryBtn")
        self.btn_load_more.clicked.connect(self._load_more_code)
        c_bar.addWidget(self.code_file_combo, 1)
        c_bar.addWidget(self.btn_load_more)
        cw_lay.addLayout(c_bar)

        self.code_preview = QPlainTextEdit()
        self.code_preview.setProperty("class", "MonoCode")
        self.code_preview.setReadOnly(True)
        self.code_preview.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.code_preview.setMinimumHeight(200)
        cw_lay.addWidget(self.code_preview, 1)
        self.gi_tabs.addTab(code_w, "Code Preview")

        self.seq_report_table = QTableWidget(0, 5)
        self.seq_report_table.setHorizontalHeaderLabels(["Accession", "Molecule", "Role", "Length", "GC %"])
        self.seq_report_table.verticalHeader().setVisible(False)
        self.seq_report_table.verticalHeader().setDefaultSectionSize(24)
        self.seq_report_table.setAlternatingRowColors(True)
        self.seq_report_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.gi_tabs.addTab(self.seq_report_table, "seq-report")

        self.gff_table = QTableWidget(0, 6)
        self.gff_table.setHorizontalHeaderLabels(["Type", "Start", "End", "Strand", "Gene / Locus", "Product"])
        self.gff_table.verticalHeader().setVisible(False)
        self.gff_table.verticalHeader().setDefaultSectionSize(24)
        self.gff_table.setAlternatingRowColors(True)
        self.gff_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.gi_tabs.addTab(self.gff_table, "GFF3 / CDS / RNA")

        lay.addWidget(self.gi_tabs, 1)
        scroll.setWidget(body)
        return scroll

    def _build_protein_inspector(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 0, 8, 6)
        lay.setSpacing(8)

        card = QFrame()
        card.setProperty("class", "Card")
        c = QVBoxLayout(card)
        c.setSpacing(6)

        self.pi_title = QLabel("Protein Details")
        self.pi_title.setProperty("class", "InspectorTitle")
        self.pi_title.setWordWrap(True)
        c.addWidget(self.pi_title)

        h = QHBoxLayout()
        self.pi_hyp_badge = QLabel("ANNOTATED")
        self.pi_hyp_badge.setProperty("class", "BadgePill")
        btn_back_gen = QPushButton("← Genome View")
        btn_back_gen.setProperty("class", "SecondaryBtn")
        btn_back_gen.clicked.connect(lambda: self.inspector_stack.setCurrentIndex(0))
        h.addWidget(self.pi_hyp_badge)
        h.addStretch()
        h.addWidget(btn_back_gen)
        c.addLayout(h)

        self.pi_meta = QLabel("WP_ Accession: - | Gene: - | Length: -")
        self.pi_meta.setProperty("class", "MutedText")
        self.pi_meta.setWordWrap(True)
        c.addWidget(self.pi_meta)

        self.pi_analysis_lbl = QLabel("4-Step Analysis Evidence: -")
        self.pi_analysis_lbl.setWordWrap(True)
        c.addWidget(self.pi_analysis_lbl)

        btn_row = QHBoxLayout()
        self.btn_pi_dl_wp = QPushButton("Download WP_ Protein & Coding DNA")
        self.btn_pi_dl_wp.setProperty("class", "SuccessBtn")
        self.btn_pi_dl_wp.clicked.connect(self._download_inspected_protein)
        btn_row.addWidget(self.btn_pi_dl_wp)
        btn_row.addStretch()
        c.addLayout(btn_row)
        lay.addWidget(card)

        n_lbl = QLabel("Genomic Context (±2 Neighboring Genes from GFF3):")
        n_lbl.setProperty("class", "MutedText")
        lay.addWidget(n_lbl)
        self.neighbors_table = QTableWidget(0, 5)
        self.neighbors_table.setHorizontalHeaderLabels(["Target", "Strand", "Coords", "Gene / Locus", "Product"])
        self.neighbors_table.verticalHeader().setVisible(False)
        self.neighbors_table.verticalHeader().setDefaultSectionSize(24)
        self.neighbors_table.setAlternatingRowColors(True)
        self.neighbors_table.setMaximumHeight(145)
        self.neighbors_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.neighbors_table)

        s_lbl = QLabel("Sequence Preview:")
        s_lbl.setProperty("class", "MutedText")
        lay.addWidget(s_lbl)
        self.pi_seq_preview = QPlainTextEdit()
        self.pi_seq_preview.setProperty("class", "MonoCode")
        self.pi_seq_preview.setReadOnly(True)
        self.pi_seq_preview.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.pi_seq_preview.setMinimumHeight(150)
        lay.addWidget(self.pi_seq_preview, 1)

        scroll.setWidget(body)
        return scroll

    # ---------------- Busy State Guard ----------------
    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        for btn in (self.btn_analyze, self.btn_go_find, self.btn_dl_formats, self.btn_pi_dl_wp, self.btn_add_existing, self.btn_remove):
            btn.setEnabled(not busy)
        self.progress.setVisible(busy)
        if status_text:
            self.status_lbl.setText(status_text)

    # ---------------- Data Refresh & Fast Virtual Selection ----------------
    def _clear_chips(self) -> None:
        while self.chips_grid.count():
            item = self.chips_grid.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            self.genome_table.setRowCount(0)
            self.protein_model.set_data([], {})
            return

        db_src = self.db_combo.currentText()
        self._assemblies = self.ctx.repo.list_assemblies(pid, db_source=db_src)
        self.lbl_gen_hdr.setText(f"{db_src} Genomes ({len(self._assemblies)})")
        theme = self.ctx.config.theme

        self.genome_table.blockSignals(True)
        self.genome_table.setRowCount(len(self._assemblies))
        for i, asm in enumerate(self._assemblies):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Checked if self.chk_gen_all.isChecked() else Qt.Unchecked)
            chk.setData(Qt.UserRole, asm.id)
            self.genome_table.setItem(i, 0, chk)
            self.genome_table.setItem(i, 1, QTableWidgetItem(asm.primary_accession))
            org_it = QTableWidgetItem(asm.organism_name or asm.primary_accession)
            org_it.setToolTip(asm.organism_name or asm.primary_accession)
            self.genome_table.setItem(i, 2, org_it)
            an = QTableWidgetItem(asm.analysis_status.value)
            if asm.analysis_status == AnalysisStatus.COMPLETED:
                an.setForeground(theme_color(theme, "success"))
            elif asm.analysis_status == AnalysisStatus.FAILED:
                an.setForeground(theme_color(theme, "danger"))
            else:
                an.setForeground(theme_color(theme, "muted"))
            self.genome_table.setItem(i, 3, an)

        if self._assemblies:
            row_to_keep = 0
            if self._selected_asm:
                for idx, a in enumerate(self._assemblies):
                    if a.id == self._selected_asm.id:
                        row_to_keep = idx
                        break
            self.genome_table.selectRow(row_to_keep)
            self.genome_table.blockSignals(False)
            self._inspect_genome(self._assemblies[row_to_keep])
        else:
            self.genome_table.blockSignals(False)
            self._selected_asm = None
            self.protein_model.set_data([], {})
            self.lbl_prot_hdr.setText("Proteins (0)")
            self.gi_title.setText(f"No genomes in {db_src}")
            self.gi_meta_lbl.setText("Click '+ Add New (Search)' or 'Add Existing Files' to populate this database.")
            self._clear_chips()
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

        # Fast lightweight SQLite fetch (~5ms even for 5,000+ proteins!)
        protein_rows = self.ctx.repo.list_proteins_light(pid, assembly_id=asm.id)
        matches = self.ctx.repo.list_protein_matches(pid, assembly_ids=[asm.id])
        match_by_acc: Dict[str, ProteinMatch] = {m.protein_accession: m for m in matches}

        self.protein_model.set_data(protein_rows, match_by_acc)
        matched_count = sum(1 for m in matches if m.protein_accession != "ANALYSIS_FAILED")
        self.lbl_prot_hdr.setText(f"Linked Proteins ({len(protein_rows):,} · {matched_count} matched)")

        db_acc = asm.refseq_accession if asm.db_source == "RefSeq" else (asm.genbank_accession if asm.db_source == "GenBank" else asm.primary_accession)
        self.gi_title.setText(asm.organism_name or asm.primary_accession)
        self.gi_db_badge.setText(f"{asm.db_source} · {db_acc or asm.primary_accession}")
        self.gi_meta_lbl.setText(
            f"Accession: {db_acc or asm.primary_accession}  ·  TaxID: {asm.taxonomy_id or '-'}  ·  "
            f"Level: {asm.assembly_level or '-'}  ·  Size: {asm.genome_size or 0:,} bp  ·  "
            f"Accessed: {(asm.accessed_at or '-')[:16].replace('T', ' ')}"
        )

        # Native 2-Column Chip Grid (safe, fast, bounded height, never overflows horizontally)
        self._clear_chips()
        valid_matches = [m for m in matches if m.protein_accession != "ANALYSIS_FAILED"]
        if not valid_matches:
            empty_lbl = QLabel("No analyzed protein matches yet. Click 'Analyze' or 'Find Protein'.")
            empty_lbl.setProperty("class", "MutedText")
            empty_lbl.setWordWrap(True)
            self.chips_grid.addWidget(empty_lbl, 0, 0, 1, 2)
        else:
            seen_chip_keys: set[tuple[str, str]] = set()
            chip_idx = 0
            for m in valid_matches:
                short_id = m.wp_accession or m.protein_accession
                key = (m.family_name.lower(), short_id)
                if key in seen_chip_keys:
                    continue
                seen_chip_keys.add(key)
                raw_label = f"{'HYP·' if m.is_hypothetical else ''}{m.family_name}: {short_id}"
                disp_label = raw_label if len(raw_label) <= 28 else (raw_label[:26] + "…")
                chip = QPushButton(disp_label)
                chip.setCursor(Qt.PointingHandCursor)
                chip.setProperty("class", _chip_class_for_match(m))
                chip.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                chip.setToolTip(f"{m.family_name} · {short_id}\n{m.protein_name}\n{m.confidence.value} ({m.match_method.value})")
                chip.clicked.connect(lambda _=False, acc=m.protein_accession: self._jump_to_protein_by_acc(acc))
                self.chips_grid.addWidget(chip, chip_idx // 2, chip_idx % 2)
                chip_idx += 1
                if chip_idx >= 24:
                    break

        # Index files on disk (FASTA first, JSONL last; lazy-load seq-report & GFF3)
        self.code_file_combo.blockSignals(True)
        self.code_file_combo.clear()
        self._seq_report_path = None
        self._gff_path = None
        self._seq_report_loaded = False
        self._gff_loaded = False
        self.seq_report_table.setRowCount(0)
        self.gff_table.setRowCount(0)

        if asm.local_dir and Path(asm.local_dir).exists():
            raw_files = [p for p in Path(asm.local_dir).iterdir() if p.is_file() and not p.name.endswith(".zip")]
            for p in _sort_preview_files(raw_files):
                self.code_file_combo.addItem(f"{p.name} ({max(1, p.stat().st_size // 1024)} KB)", str(p))
                low = p.name.lower()
                if low == "sequence_report.jsonl":
                    self._seq_report_path = p
                elif low.endswith((".gff", ".gff3")):
                    self._gff_path = p
        self.code_file_combo.blockSignals(False)
        self._load_selected_code_file()
        self._on_gi_subtab_changed(self.gi_tabs.currentIndex())

    def _on_gi_subtab_changed(self, idx: int) -> None:
        if idx == 1 and not self._seq_report_loaded:
            self._seq_report_loaded = True
            seq_rows = parse_seq_report_jsonl(self._seq_report_path) if self._seq_report_path else []
            self.seq_report_table.setRowCount(len(seq_rows))
            for i, r in enumerate(seq_rows):
                for j, k in enumerate(["accession", "chr_name", "role", "length", "gc_percent"]):
                    self.seq_report_table.setItem(i, j, QTableWidgetItem(str(r.get(k) or "")))
        elif idx == 2 and not self._gff_loaded:
            self._gff_loaded = True
            gff_rows = parse_gff3_features(self._gff_path, limit=250) if self._gff_path else []
            self.gff_table.setRowCount(len(gff_rows))
            for i, r in enumerate(gff_rows):
                vals = [r["type"], r["start"], r["end"], r["strand"], r["gene"] or r["locus_tag"], r["product"]]
                for j, v in enumerate(vals):
                    self.gff_table.setItem(i, j, QTableWidgetItem(v))

    def _load_selected_code_file(self) -> None:
        fpath = self.code_file_combo.currentData()
        if not fpath:
            self._preview_file = None
            self.code_preview.setPlainText("No downloaded files on disk yet. Choose formats above and click 'Download Formats'.")
            self.btn_load_more.setEnabled(False)
            return
        self._preview_file = Path(fpath)
        text, has_more, next_line = read_file_preview(self._preview_file, start_line=0, max_lines=250, max_bytes=32768)
        self._preview_next_line = next_line
        self.code_preview.setPlainText(text)
        self.btn_load_more.setEnabled(has_more)

    def _load_more_code(self) -> None:
        if not self._preview_file:
            return
        text, has_more, next_line = read_file_preview(
            self._preview_file, start_line=self._preview_next_line, max_lines=300, max_bytes=32768
        )
        self._preview_next_line = next_line
        self.code_preview.appendPlainText(text)
        self.btn_load_more.setEnabled(has_more)

    def _open_selected_genome_folder(self) -> None:
        if self._selected_asm and self._selected_asm.local_dir:
            reveal_in_file_manager(self._selected_asm.local_dir)

    def _schedule_filter(self, text: str) -> None:
        self._pending_filter_text = text
        self._filter_timer.start()

    def _apply_debounced_filter(self) -> None:
        self.protein_proxy.set_filter_query(self._pending_filter_text)

    def _on_matched_only_toggled(self, checked: bool) -> None:
        self.protein_proxy.set_matched_only(checked)

    def _jump_to_protein_by_acc(self, acc: str) -> None:
        for src_row in range(self.protein_model.rowCount()):
            p = self.protein_model.protein_at(src_row)
            if p and (p.protein_accession == acc or p.wp_accession == acc):
                src_idx = self.protein_model.index(src_row, 0)
                proxy_idx = self.protein_proxy.mapFromSource(src_idx)
                if proxy_idx.isValid():
                    self.protein_view.selectRow(proxy_idx.row())
                self._inspect_protein(p)
                return

    def _on_protein_row_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            return
        src_idx = self.protein_proxy.mapToSource(current)
        prot = self.protein_model.protein_at(src_idx.row())
        if prot is not None:
            self._inspect_protein(prot)

    def _inspect_protein(self, prot: Protein) -> None:
        self._selected_prot = prot
        self.inspector_stack.setCurrentIndex(1)
        pid = self.ctx.project_service.active_project_id
        matches = self.ctx.repo.list_protein_matches(pid, assembly_ids=[prot.assembly_id]) if pid else []
        hit = next((m for m in matches if m.protein_accession == prot.protein_accession), None)

        self.pi_title.setText(prot.protein_name or prot.protein_accession)
        if prot.is_hypothetical:
            self.pi_hyp_badge.setText("HYPOTHETICAL PROTEIN")
            self.pi_hyp_badge.setProperty("class", "BadgeHyp")
        else:
            self.pi_hyp_badge.setText(hit.confidence.value if hit else "ANNOTATED")
            self.pi_hyp_badge.setProperty("class", "BadgePill")
        self.pi_hyp_badge.style().unpolish(self.pi_hyp_badge)
        self.pi_hyp_badge.style().polish(self.pi_hyp_badge)

        self.pi_meta.setText(
            f"WP_ Accession: {prot.wp_accession or '-'}  ·  Protein ID: {prot.protein_accession}  ·  "
            f"Gene: {prot.gene_name or '-'}  ·  Locus: {prot.locus_tag or '-'}  ·  Length: {prot.length} aa"
        )
        if hit:
            self.pi_analysis_lbl.setText(
                f"4-Step Evidence: {hit.confidence.value} ({hit.match_method.value}) — Family: {hit.family_name} · "
                f"Id: {hit.identity or '-'}% · Cov: {hit.coverage or '-'}% · E: {hit.evalue or '-'} · {hit.notes}"
            )
        else:
            self.pi_analysis_lbl.setText(
                "4-Step Evidence: Not yet matched to a target family. Click 'Analyze' to run Annotation / BLASTp / HMMER."
            )

        # Operon / ±2 genomic context from GFF3 (bounded to files <= 25 MB for instant responsiveness)
        neighbors: List[Dict[str, str]] = []
        if self._gff_path and self._gff_path.is_file() and self._gff_path.stat().st_size <= 25 * 1024 * 1024:
            neighbors = get_genomic_neighbors(
                self._gff_path, prot.wp_accession or prot.protein_accession, prot.locus_tag, window=2
            )
        theme = self.ctx.config.theme
        self.neighbors_table.setRowCount(len(neighbors))
        for i, n in enumerate(neighbors):
            vals = ["★ THIS" if n["is_target"] == "YES" else "", n["strand"], f"{n['start']}..{n['end']}", n["gene"] or n["locus_tag"], n["product"]]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if n["is_target"] == "YES":
                    it.setForeground(theme_color(theme, "success"))
                self.neighbors_table.setItem(i, j, it)

        # Extract exact sequence from local FASTA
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

    # ---------------- Actions: Find Protein, Download, Analyze, Import, Table ----------------
    def focus_find_protein(self) -> None:
        self.find_bar_wrap.setVisible(True)
        self.find_prot_edit.setFocus()

    def _toggle_find_protein_bar(self) -> None:
        vis = not self.find_bar_wrap.isVisible()
        self.find_bar_wrap.setVisible(vis)
        if vis:
            self.find_prot_edit.setFocus()

    def _on_find_protein_changed(self, text: str) -> None:
        sug = self.ctx.protein_dictionary.suggest(text)
        self.find_prot_edit.set_suggestion(sug)
        self.find_ghost_lbl.setText(sug.ghost_hint)
        self.find_ghost_lbl.setProperty("class", "GhostHintActive" if sug.can_tab_accept else "GhostHint")
        self.find_ghost_lbl.style().unpolish(self.find_ghost_lbl)
        self.find_ghost_lbl.style().polish(self.find_ghost_lbl)
        self.prot_filter_edit.blockSignals(True)
        self.prot_filter_edit.setText(text)
        self.prot_filter_edit.blockSignals(False)
        self._schedule_filter(text)

    def _run_inline_protein_search(self) -> None:
        if self._busy:
            return
        q = self.find_prot_edit.text().strip()
        if not q or not self._selected_asm or self._selected_asm.id is None:
            return
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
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

        self._set_busy(True, f"Downloading formats for {self._selected_asm.primary_accession}...")
        self.progress.setRange(0, 0)
        asm = self._selected_asm

        def done(_files):
            self.progress.setRange(0, 100)
            self._set_busy(False, f"Downloaded selected formats for {asm.primary_accession}.")
            self.ctx.refresh_protein_dictionary()
            self.refresh()
            self.files_updated.emit()

        def err(msg):
            self.progress.setRange(0, 100)
            self._set_busy(False, f"Download failed: {msg}")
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
        self._set_busy(True, f"Fetching {prot.wp_accession or prot.protein_accession} from NCBI...")
        self.progress.setRange(0, 0)

        def done(res):
            self.progress.setRange(0, 100)
            self._set_busy(False, "WP_ download complete.")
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
            self.progress.setRange(0, 100)
            self._set_busy(False, f"Download error: {msg}")
            QMessageBox.critical(self, "Download Error", msg)

        run_in_qthread(self, lambda _p: self.ctx.workflow_service.download_selected_wp_proteins(pid, [item], False), done, err)

    def _import_existing_files(self) -> None:
        if self._busy:
            return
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
        msg = f"Imported {imported} file(s) into Local."
        if errors:
            msg += "\n\nRejected invalid files:\n• " + "\n• ".join(errors)
        QMessageBox.information(self, "Import Complete", msg)

    def _run_analyze_dialog(self) -> None:
        if self._busy:
            return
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
        self._set_busy(True, f"Analyzing {len(asm_ids)} genome(s)...")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)

        def work(emit_prog):
            run = self.ctx.workflow_service.run_protein_analysis(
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
            # Refresh dictionary terms in background thread so main thread stays instant!
            terms = self.ctx.repo.list_distinct_protein_terms(pid)
            return run, terms

        def done(payload):
            run, terms = payload
            self.ctx.protein_dictionary.update_project_terms(terms)
            self._set_busy(
                False,
                f"Analysis finished ({run.status.value}): {run.completed_assemblies}/{run.total_assemblies} ok, {run.failed_assemblies} failed.",
            )
            self.refresh()
            self.files_updated.emit()
            if run.failed_assemblies > 0:
                QMessageBox.warning(self, "Analysis Issues", run.error_message or "Some assemblies failed. Check Logs.")

        def err(msg):
            self._set_busy(False, f"Analysis error: {msg}")
            QMessageBox.critical(self, "Analysis Failed", msg)

        run_in_qthread(
            self,
            work,
            done,
            err,
            on_progress=lambda pct, msg: (self.progress.setValue(int(pct)), self.status_lbl.setText(msg)),
        )

    def _remove_checked_genomes(self) -> None:
        if self._busy:
            return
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
