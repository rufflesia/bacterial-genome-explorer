from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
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

from app.analysis.query_parser import (
    detect_query_type,
    parse_datasets_dsl,
    parse_multisearch_input,
    spreadsheet_to_multisearch_text,
)
from app.core.application import ApplicationContext
from app.domain.models.entities import ProteinFamily
from app.ui.qt_worker import run_in_qthread
from app.ui.theme_helpers import theme_color
from app.ui.widgets.ghost_input import GhostLineEdit, GhostTextEdit


class DatasetsSyntaxHighlighter(QSyntaxHighlighter):
    def __init__(self, parent, theme_getter) -> None:
        super().__init__(parent)
        self._get_theme = theme_getter

    def _fmt(self, role: str, bold: bool = False) -> QTextCharFormat:
        f = QTextCharFormat()
        f.setForeground(theme_color(self._get_theme(), role))
        if bold:
            f.setFontWeight(QFont.Bold)
        return f

    def highlightBlock(self, text: str) -> None:
        kw = self._fmt("info", bold=True)
        flg = self._fmt("success")
        acc = self._fmt("warning")
        st = self._fmt("purple")
        for m in re.finditer(r"\b(datasets|summary|download|annotation|genome|gene|taxon|accession|bioproject)\b", text):
            self.setFormat(m.start(), m.end() - m.start(), kw)
        for m in re.finditer(r"--[a-z-]+", text):
            self.setFormat(m.start(), m.end() - m.start(), flg)
        for m in re.finditer(r"\b(?:GC[AF]|WP|NP|PRJ[NED][A-Z])_[A-Za-z0-9.]+|\bPRJ[NED][A-Z]\d+\b", text):
            self.setFormat(m.start(), m.end() - m.start(), acc)
        for m in re.finditer(r'"[^"]*"', text):
            self.setFormat(m.start(), m.end() - m.start(), st)


class SearchPage(QWidget):
    files_added = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._genome_results: List[Dict[str, Any]] = []
        self._protein_results: List[Dict[str, Any]] = []
        self._pending_proteins: List[str] = []
        self._override_as_genome: bool = False
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(8)

        # Resizable Vertical Splitter: Top = Search Modes + IDE | Bottom = Results
        main_split = QSplitter(Qt.Vertical)

        top_section = QWidget()
        top_lay = QVBoxLayout(top_section)
        top_lay.setContentsMargins(0, 0, 0, 0)
        top_lay.setSpacing(8)

        self.mode_tabs = QTabWidget()

        # Tab 1: Smart Search
        t_smart = QWidget()
        ts = QVBoxLayout(t_smart)
        ts.setContentsMargins(10, 10, 10, 10)
        ts.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.search_type_combo = QComboBox()
        self.search_type_combo.addItems(["Auto Detect", "Organism Name", "Accession (GCF/GCA)", "Protein / WP_", "BioProject", "TaxID"])
        self.db_combo = QComboBox()
        self.db_combo.addItems(["RefSeq", "GenBank"])
        self.db_combo.setCurrentText(ctx.config.default_database if ctx.config.default_database in ("RefSeq", "GenBank") else "RefSeq")

        self.query_edit = GhostLineEdit()
        self.query_edit.setPlaceholderText("Type organism, GCF_/GCA_, WP_, PRJNA..., TaxID, or protein name (Tab accepts suggestion)...")
        self.query_edit.textChanged.connect(self._on_smart_query_changed)
        self.query_edit.returnPressed.connect(self._run_smart_search)

        self.btn_search = QPushButton("Search")
        self.btn_search.clicked.connect(self._run_smart_search)

        for w in (self.search_type_combo, self.db_combo, self.query_edit, self.btn_search):
            bar.addWidget(w, 1 if w is self.query_edit else 0)
        ts.addLayout(bar)

        hint_row = QHBoxLayout()
        hint_row.setSpacing(8)
        self.detect_badge = QLabel("Mode: Auto")
        self.detect_badge.setProperty("class", "BadgePill")
        self.btn_flip_detect = QPushButton("Search as Organism instead")
        self.btn_flip_detect.setProperty("class", "LinkBtn")
        self.btn_flip_detect.setVisible(False)
        self.btn_flip_detect.clicked.connect(self._flip_detected_to_genome)

        self.ghost_hint_lbl = QLabel("")
        self.ghost_hint_lbl.setProperty("class", "GhostHint")
        self.ghost_hint_lbl.setWordWrap(True)
        hint_row.addWidget(self.detect_badge)
        hint_row.addWidget(self.btn_flip_detect)
        hint_row.addWidget(self.ghost_hint_lbl, 1)
        ts.addLayout(hint_row)

        flt_row = QHBoxLayout()
        flt_row.setSpacing(14)
        self.chk_complete = QCheckBox("Complete Genome only")
        self.chk_reference = QCheckBox("Reference only")
        self.chk_annotated = QCheckBox("Annotated (has proteins)")
        self.chk_annotated.setChecked(True)
        for c in (self.chk_complete, self.chk_reference, self.chk_annotated):
            flt_row.addWidget(c)
        flt_row.addStretch()
        ts.addLayout(flt_row)
        ts.addStretch()
        self.mode_tabs.addTab(t_smart, "Smart Search")

        # Tab 2: Dedicated Protein Search
        t_prot = QWidget()
        tp = QVBoxLayout(t_prot)
        tp.setContentsMargins(10, 10, 10, 10)
        tp.setSpacing(8)
        pr = QHBoxLayout()
        pr.setSpacing(6)
        self.prot_query_edit = GhostLineEdit()
        self.prot_query_edit.setPlaceholderText("Protein name or WP_ accession (e.g. PspA, rpoB, WP_000419283.1 — Tab completes)...")
        self.prot_query_edit.textChanged.connect(self._on_prot_query_changed)
        self.prot_query_edit.returnPressed.connect(self._run_dedicated_protein_search)
        btn_psearch = QPushButton("Search NCBI Protein")
        btn_psearch.clicked.connect(self._run_dedicated_protein_search)
        pr.addWidget(self.prot_query_edit, 1)
        pr.addWidget(btn_psearch)
        tp.addLayout(pr)
        self.prot_ghost_lbl = QLabel("")
        self.prot_ghost_lbl.setProperty("class", "GhostHint")
        self.prot_ghost_lbl.setWordWrap(True)
        tp.addWidget(self.prot_ghost_lbl)
        tp.addStretch()
        self.mode_tabs.addTab(t_prot, "Protein Search")

        # Tab 3: Multi-Search + CSV/Excel Converter
        t_multi = QWidget()
        tm = QVBoxLayout(t_multi)
        tm.setContentsMargins(10, 10, 10, 10)
        tm.setSpacing(6)
        m_top = QHBoxLayout()
        m_top.setSpacing(6)
        m_info = QLabel('Format:  organism, GCF_..., protein: PspA PspC "surface protein A"  (Tab accepts protein hint)')
        m_info.setProperty("class", "MutedText")
        btn_load_sheet = QPushButton("Convert CSV / Excel → Query")
        btn_load_sheet.setProperty("class", "SecondaryBtn")
        btn_load_sheet.clicked.connect(self._import_spreadsheet_to_multisearch)
        btn_run_multi = QPushButton("Run Multi-Search")
        btn_run_multi.setProperty("class", "SuccessBtn")
        btn_run_multi.clicked.connect(self._run_multisearch)
        m_top.addWidget(m_info, 1)
        m_top.addWidget(btn_load_sheet)
        m_top.addWidget(btn_run_multi)
        tm.addLayout(m_top)

        self.multi_edit = GhostTextEdit()
        self.multi_edit.setPlaceholderText(
            "Streptococcus pneumoniae, GCF_000006885.1, protein: PspA PspC Ply\n"
            "GCF_000005845.2, protein: rpoB gyrA"
        )
        self.multi_edit.setMinimumHeight(76)
        self.multi_edit.textChanged.connect(self._on_multi_text_changed)
        tm.addWidget(self.multi_edit, 1)

        self.multi_ghost_lbl = QLabel("")
        self.multi_ghost_lbl.setProperty("class", "GhostHint")
        tm.addWidget(self.multi_ghost_lbl)
        self.mode_tabs.addTab(t_multi, "Multi-Search & CSV/Excel")

        top_lay.addWidget(self.mode_tabs, 1)

        # Collapsible Mini Datasets IDE bar
        ide_bar = QHBoxLayout()
        ide_bar.setSpacing(8)
        self.btn_toggle_ide = QPushButton("▸ Mini Datasets Query IDE (Code Mode)")
        self.btn_toggle_ide.setProperty("class", "SecondaryBtn")
        self.btn_toggle_ide.clicked.connect(self._toggle_ide)
        self.status_lbl = QLabel("Ready to query NCBI Datasets v2.")
        self.status_lbl.setProperty("class", "MutedText")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(160)
        self.progress.setVisible(False)
        ide_bar.addWidget(self.btn_toggle_ide)
        ide_bar.addWidget(self.status_lbl, 1)
        ide_bar.addWidget(self.progress)
        top_lay.addLayout(ide_bar)

        self.ide_card = QFrame()
        self.ide_card.setProperty("class", "Card")
        il = QVBoxLayout(self.ide_card)
        il.setSpacing(6)
        ide_hdr = QHBoxLayout()
        self.ide_syntax_lbl = QLabel('DSL Ready — e.g.: summary genome taxon "Escherichia coli" --assembly-source RefSeq --assembly-level complete --annotated')
        self.ide_syntax_lbl.setProperty("class", "MutedText")
        self.ide_syntax_lbl.setWordWrap(True)
        btn_run_dsl = QPushButton("Run DSL Query")
        btn_run_dsl.setProperty("class", "SuccessBtn")
        btn_run_dsl.clicked.connect(self._run_dsl_query)
        ide_hdr.addWidget(self.ide_syntax_lbl, 1)
        ide_hdr.addWidget(btn_run_dsl)
        il.addLayout(ide_hdr)

        self.dsl_edit = QPlainTextEdit()
        self.dsl_edit.setProperty("class", "MonoCode")
        self.dsl_edit.setPlaceholderText('summary genome taxon "Streptococcus pneumoniae" --assembly-source RefSeq --assembly-level complete --limit 15')
        self.dsl_edit.setMaximumHeight(74)
        self._highlighter = DatasetsSyntaxHighlighter(self.dsl_edit.document(), lambda: self.ctx.config.theme)
        self.dsl_edit.textChanged.connect(self._validate_dsl_live)
        il.addWidget(self.dsl_edit)
        self.ide_card.setVisible(False)
        top_lay.addWidget(self.ide_card)

        main_split.addWidget(top_section)

        # ---- Bottom Results Pane ----
        bottom_section = QWidget()
        bot_lay = QVBoxLayout(bottom_section)
        bot_lay.setContentsMargins(0, 4, 0, 0)
        bot_lay.setSpacing(6)

        res_hdr = QHBoxLayout()
        res_hdr.setSpacing(6)
        self.res_title = QLabel("Search Results (0)")
        self.res_title.setProperty("class", "SectionAccent")
        btn_sel_all = QPushButton("All")
        btn_sel_all.setProperty("class", "SecondaryBtn")
        btn_sel_all.clicked.connect(lambda: self._check_all_results(True))
        btn_sel_none = QPushButton("None")
        btn_sel_none.setProperty("class", "SecondaryBtn")
        btn_sel_none.clicked.connect(lambda: self._check_all_results(False))
        self.btn_expand = QPushButton("Expand / Inspect")
        self.btn_expand.setProperty("class", "SecondaryBtn")
        self.btn_expand.clicked.connect(self._open_expanded_inspector)
        self.btn_add_files = QPushButton("OK — Add to Files")
        self.btn_add_files.setProperty("class", "SuccessBtn")
        self.btn_add_files.clicked.connect(self._confirm_and_add_to_files)

        for w in (self.res_title, btn_sel_all, btn_sel_none):
            res_hdr.addWidget(w)
        res_hdr.addStretch()
        res_hdr.addWidget(self.btn_expand)
        res_hdr.addWidget(self.btn_add_files)
        bot_lay.addLayout(res_hdr)

        self.result_tabs = QTabWidget()

        self.genome_res_table = QTableWidget(0, 8)
        self.genome_res_table.setHorizontalHeaderLabels([
            "", "DB", "Accession", "Organism", "TaxID", "Level", "Size (bp)", "Release Date",
        ])
        self.genome_res_table.verticalHeader().setVisible(False)
        self.genome_res_table.verticalHeader().setDefaultSectionSize(25)
        self.genome_res_table.setAlternatingRowColors(True)
        self.genome_res_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.genome_res_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.genome_res_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.genome_res_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)

        self.prot_res_table = QTableWidget(0, 6)
        self.prot_res_table.setHorizontalHeaderLabels(["", "WP_ / Accession", "Protein Name", "Organism", "Length", "Hypothetical"])
        self.prot_res_table.verticalHeader().setVisible(False)
        self.prot_res_table.verticalHeader().setDefaultSectionSize(25)
        self.prot_res_table.setAlternatingRowColors(True)
        self.prot_res_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.prot_res_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.prot_res_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.prot_res_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)

        self.failed_table = QTableWidget(0, 3)
        self.failed_table.setHorizontalHeaderLabels(["Line", "Query Key", "Failure Reason"])
        self.failed_table.verticalHeader().setVisible(False)
        self.failed_table.verticalHeader().setDefaultSectionSize(25)
        self.failed_table.setAlternatingRowColors(True)
        self.failed_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)

        self.result_tabs.addTab(self.genome_res_table, "Genomes (0)")
        self.result_tabs.addTab(self.prot_res_table, "Proteins (0)")
        self.result_tabs.addTab(self.failed_table, "Failed Keys (0)")
        bot_lay.addWidget(self.result_tabs, 1)

        main_split.addWidget(bottom_section)
        main_split.setSizes([235, 390])
        root.addWidget(main_split, 1)

    def focus_search_input(self) -> None:
        self.mode_tabs.setCurrentIndex(0)
        self.query_edit.setFocus()

    def refresh(self) -> None:
        self.ctx.refresh_protein_dictionary()
        self._highlighter.rehighlight()

    # ---------------- Non-Destructive Ghost-Text + Tab Completion ----------------
    def _set_hint_label(self, lbl: QLabel, text: str, active: bool) -> None:
        lbl.setText(text)
        lbl.setProperty("class", "GhostHintActive" if active else "GhostHint")
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)

    def _on_smart_query_changed(self, text: str) -> None:
        self._override_as_genome = False
        qtype = detect_query_type(text, self.ctx.protein_dictionary)
        labels = {
            "empty": "Mode: Auto",
            "genome_accession": "Detected: Genome Accession",
            "protein_accession": "Detected: Protein / WP_",
            "bioproject": "Detected: BioProject",
            "biosample": "Detected: BioSample",
            "taxid": "Detected: NCBI TaxID",
            "protein_name": "Detected: Protein / Gene",
            "organism_name": "Detected: Organism Name",
        }
        self.detect_badge.setText(labels.get(qtype, "Mode: Auto"))
        self.btn_flip_detect.setVisible(qtype == "protein_name" and self.search_type_combo.currentText() == "Auto Detect")

        if qtype in ("protein_name", "organism_name"):
            sug = self.ctx.protein_dictionary.suggest(text)
            self.query_edit.set_suggestion(sug)
            self._set_hint_label(self.ghost_hint_lbl, sug.ghost_hint, sug.can_tab_accept)
        else:
            self.query_edit.set_suggestion(None)
            self._set_hint_label(self.ghost_hint_lbl, "", False)

    def _flip_detected_to_genome(self) -> None:
        self._override_as_genome = True
        self.detect_badge.setText("Override: Search as Organism")
        self.btn_flip_detect.setVisible(False)

    def _on_prot_query_changed(self, text: str) -> None:
        sug = self.ctx.protein_dictionary.suggest(text)
        self.prot_query_edit.set_suggestion(sug)
        self._set_hint_label(self.prot_ghost_lbl, sug.ghost_hint, sug.can_tab_accept)

    def _on_multi_text_changed(self) -> None:
        cur_pos = self.multi_edit.textCursor().position()
        prefix_text = self.multi_edit.toPlainText()[:cur_pos]
        current_line = prefix_text.splitlines()[-1] if prefix_text else ""
        if "protein" in current_line.lower() or ":" in current_line:
            sug = self.ctx.protein_dictionary.suggest(current_line)
            self.multi_edit.set_suggestion(sug)
            self._set_hint_label(self.multi_ghost_lbl, sug.ghost_hint, sug.can_tab_accept)
        else:
            self.multi_edit.set_suggestion(None)
            self._set_hint_label(self.multi_ghost_lbl, "", False)

    # ---------------- Mini Datasets IDE ----------------
    def _toggle_ide(self) -> None:
        vis = not self.ide_card.isVisible()
        self.ide_card.setVisible(vis)
        self.btn_toggle_ide.setText("▾ Mini Datasets Query IDE (Code Mode)" if vis else "▸ Mini Datasets Query IDE (Code Mode)")

    def _validate_dsl_live(self) -> None:
        txt = self.dsl_edit.toPlainText().strip()
        if not txt:
            self.ide_syntax_lbl.setText("DSL Ready — type 'summary genome taxon ...' or 'download gene accession WP_...'")
            self.ide_syntax_lbl.setProperty("class", "MutedText")
        else:
            try:
                cmd = parse_datasets_dsl(txt)
                self.ide_syntax_lbl.setText(f"✓ Valid syntax: {cmd.action} {cmd.resource} {cmd.selector} ({len(cmd.targets)} target)")
                self.ide_syntax_lbl.setProperty("class", "SectionGreen")
            except ValueError as exc:
                self.ide_syntax_lbl.setText(f"Syntax hint: {exc}")
                self.ide_syntax_lbl.setProperty("class", "GhostHintActive")
        self.ide_syntax_lbl.style().unpolish(self.ide_syntax_lbl)
        self.ide_syntax_lbl.style().polish(self.ide_syntax_lbl)

    def _run_dsl_query(self) -> None:
        if self._busy:
            return
        try:
            cmd = parse_datasets_dsl(self.dsl_edit.toPlainText())
        except ValueError as exc:
            QMessageBox.warning(self, "DSL Syntax Error", str(exc))
            return

        self._set_busy(True, f"Running DSL: {cmd.action} {cmd.resource} {cmd.selector}...")

        def work(_emit):
            if cmd.resource == "gene":
                return ("proteins", self.ctx.ncbi_manager.search_proteins_remote(cmd.targets[0], limit=cmd.limit))
            if cmd.action == "annotation":
                rows = self.ctx.ncbi_manager.get_annotation_report(cmd.targets[0], limit=cmd.limit)
                return ("annotation", rows)
            if cmd.selector == "accession" and len(cmd.targets) > 1:
                return ("genomes", self.ctx.ncbi_manager.search_assemblies_batch(cmd.targets))
            return (
                "genomes",
                self.ctx.ncbi_manager.search_assemblies(
                    cmd.targets[0],
                    limit=cmd.limit,
                    assembly_source=cmd.assembly_source,
                    assembly_level=cmd.assembly_level,
                    reference_only=cmd.reference_only,
                    annotated_only=cmd.annotated_only,
                ),
            )

        def done(payload):
            self._set_busy(False, "DSL query finished.")
            kind, data = payload
            if kind == "genomes":
                self._populate_genome_results(data)
            elif kind == "proteins":
                self._populate_protein_results(data)
            else:
                self._populate_protein_results([
                    {
                        "protein_accession": r.get("wp_accession") or r.get("locus_tag") or "",
                        "wp_accession": r.get("wp_accession") or "",
                        "protein_name": f"{r.get('symbol') or ''} {r.get('name') or ''}".strip(),
                        "organism_name": cmd.targets[0],
                        "length": 0,
                        "is_hypothetical": "hypothetical" in (r.get("name") or "").lower(),
                    }
                    for r in data
                ])

        run_in_qthread(self, work, done, self._on_error)

    # ---------------- Search Execution ----------------
    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self._busy = busy
        self.btn_search.setEnabled(not busy)
        self.progress.setVisible(busy)
        self.progress.setRange(0, 0 if busy else 100)
        if msg:
            self.status_lbl.setText(msg)

    def _on_error(self, msg: str) -> None:
        self._set_busy(False, f"Search failed: {msg}")
        self.ctx.repo.add_app_log("ERROR", "search", msg, project_id=self.ctx.project_service.active_project_id)
        QMessageBox.critical(self, "Search Error", msg)

    def _run_smart_search(self) -> None:
        q = self.query_edit.text().strip()
        if not q or self._busy:
            return
        mode = self.search_type_combo.currentText()
        qtype = detect_query_type(q, self.ctx.protein_dictionary)

        is_protein_search = (
            mode == "Protein / WP_"
            or (mode == "Auto Detect" and not self._override_as_genome and qtype in ("protein_accession", "protein_name"))
        )
        if is_protein_search:
            self._execute_protein_search(q)
            return

        db_src = self.db_combo.currentText()
        asm_lvl = "complete_genome" if self.chk_complete.isChecked() else None
        ref_only = self.chk_reference.isChecked()
        ann_only = self.chk_annotated.isChecked()
        self._pending_proteins = []

        self._set_busy(True, f"Querying NCBI ({db_src}) for '{q}'...")

        def work(_emit):
            return self.ctx.ncbi_manager.search_assemblies(
                q, limit=30, assembly_source=db_src, assembly_level=asm_lvl,
                reference_only=ref_only, annotated_only=ann_only,
            )

        def done(res: List[Dict[str, Any]]):
            self._set_busy(False, f"Found {len(res)} {db_src} genome(s) for '{q}'." if res else f"No results returned by NCBI (empty 200) for '{q}'.")
            self._populate_genome_results(res)
            self.ctx.repo.add_app_log("INFO", "search", f"Genome search '{q}' ({db_src}) -> {len(res)} result(s).", project_id=self.ctx.project_service.active_project_id)

        run_in_qthread(self, work, done, self._on_error)

    def _run_dedicated_protein_search(self) -> None:
        q = self.prot_query_edit.text().strip()
        if q and not self._busy:
            self._execute_protein_search(q)

    def _execute_protein_search(self, query: str) -> None:
        self._set_busy(True, f"Searching NCBI Protein database for '{query}'...")

        def done(rows: List[Dict[str, Any]]):
            self._set_busy(False, f"Found {len(rows)} protein record(s) for '{query}'.")
            self._populate_protein_results(rows)
            self.ctx.repo.add_app_log("INFO", "search", f"Protein search '{query}' -> {len(rows)} record(s).", project_id=self.ctx.project_service.active_project_id)

        run_in_qthread(self, lambda _p: self.ctx.ncbi_manager.search_proteins_remote(query, limit=30), done, self._on_error)

    def _import_spreadsheet_to_multisearch(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(self, "Select CSV or Excel File", "", "Spreadsheets (*.csv *.xlsx *.xls)")
        if not fpath:
            return
        try:
            text, cols = spreadsheet_to_multisearch_text(Path(fpath))
            self.multi_edit.setPlainText(text)
            self.status_lbl.setText(f"Converted spreadsheet ({', '.join(cols)}) into Multi-Search query lines.")
        except Exception as exc:
            QMessageBox.critical(self, "Conversion Error", str(exc))

    def _run_multisearch(self) -> None:
        raw = self.multi_edit.toPlainText().strip()
        if not raw or self._busy:
            return
        entries = parse_multisearch_input(raw)
        if not entries:
            return

        db_src = self.db_combo.currentText()
        self._set_busy(True, f"Running Multi-Search across {len(entries)} line(s)...")

        def work(_emit):
            found_genomes: List[Dict[str, Any]] = []
            seen_accs: set[str] = set()
            failed: List[Dict[str, str]] = []
            proteins_to_search: List[str] = []

            batch_accs: List[tuple[int, str]] = []
            other_queries: List[tuple[int, str]] = []

            for e in entries:
                if e.error:
                    failed.append({"line": str(e.line_number), "key": e.raw_line, "reason": e.error})
                    continue
                for p in e.proteins:
                    if p not in proteins_to_search:
                        proteins_to_search.append(p)
                for tgt in e.targets:
                    qt = detect_query_type(tgt, self.ctx.protein_dictionary)
                    if qt == "genome_accession":
                        batch_accs.append((e.line_number, tgt))
                    else:
                        other_queries.append((e.line_number, tgt))

            if batch_accs:
                try:
                    batch_res = self.ctx.ncbi_manager.search_assemblies_batch([a for _, a in batch_accs])
                    returned_set = {r["primary_accession"].upper() for r in batch_res}
                    for r in batch_res:
                        if r["primary_accession"] not in seen_accs:
                            seen_accs.add(r["primary_accession"])
                            found_genomes.append(r)
                    for ln, acc in batch_accs:
                        if acc.upper() not in returned_set:
                            failed.append({"line": str(ln), "key": acc, "reason": "Empty 200 response — accession not found on NCBI."})
                except Exception as exc:
                    for ln, acc in batch_accs:
                        failed.append({"line": str(ln), "key": acc, "reason": str(exc)})

            for ln, tgt in other_queries:
                try:
                    res = self.ctx.ncbi_manager.search_assemblies(tgt, limit=5, assembly_source=db_src, annotated_only=True)
                    if not res:
                        failed.append({"line": str(ln), "key": tgt, "reason": f"No {db_src} assemblies matched '{tgt}'."})
                    else:
                        for r in res[:3]:
                            if r["primary_accession"] not in seen_accs:
                                seen_accs.add(r["primary_accession"])
                                found_genomes.append(r)
                except Exception as exc:
                    failed.append({"line": str(ln), "key": tgt, "reason": str(exc)})

            return found_genomes, failed, proteins_to_search

        def done(payload):
            genomes, failed, prots = payload
            self._pending_proteins = prots
            self._set_busy(
                False,
                f"Multi-Search finished: {len(genomes)} genome(s), {len(failed)} failed key(s)"
                + (f", proteins queued: {', '.join(prots)}" if prots else "."),
            )
            self._populate_genome_results(genomes)
            self._populate_failed_keys(failed)
            if failed and not genomes:
                self.result_tabs.setCurrentIndex(2)

        run_in_qthread(self, work, done, self._on_error)

    # ---------------- Results Population & Add to Files ----------------
    def _populate_genome_results(self, rows: List[Dict[str, Any]]) -> None:
        self._genome_results = rows
        self.genome_res_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Checked if len(rows) <= 3 else Qt.Unchecked)
            self.genome_res_table.setItem(i, 0, chk)
            for j, k in enumerate(["db_source", "primary_accession", "organism_name", "taxonomy_id", "assembly_level", "genome_size", "release_date"], start=1):
                self.genome_res_table.setItem(i, j, QTableWidgetItem(str(r.get(k) or "")))
        self.result_tabs.setTabText(0, f"Genomes ({len(rows)})")
        self.result_tabs.setCurrentIndex(0)
        self.res_title.setText(f"Search Results ({len(rows)} genomes)")

    def _populate_protein_results(self, rows: List[Dict[str, Any]]) -> None:
        self._protein_results = rows
        self.prot_res_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Checked if len(rows) == 1 else Qt.Unchecked)
            self.prot_res_table.setItem(i, 0, chk)
            vals = [
                r.get("wp_accession") or r.get("protein_accession") or "",
                r.get("protein_name") or "",
                r.get("organism_name") or "",
                str(r.get("length") or ""),
                "YES" if r.get("is_hypothetical") else "NO",
            ]
            for j, v in enumerate(vals, start=1):
                self.prot_res_table.setItem(i, j, QTableWidgetItem(v))
        self.result_tabs.setTabText(1, f"Proteins ({len(rows)})")
        self.result_tabs.setCurrentIndex(1)
        self.res_title.setText(f"Search Results ({len(rows)} proteins)")

    def _populate_failed_keys(self, failed: List[Dict[str, str]]) -> None:
        theme = self.ctx.config.theme
        self.failed_table.setRowCount(len(failed))
        for i, f in enumerate(failed):
            self.failed_table.setItem(i, 0, QTableWidgetItem(f["line"]))
            self.failed_table.setItem(i, 1, QTableWidgetItem(f["key"]))
            err_it = QTableWidgetItem(f["reason"])
            err_it.setForeground(theme_color(theme, "danger"))
            self.failed_table.setItem(i, 2, err_it)
        self.result_tabs.setTabText(2, f"Failed Keys ({len(failed)})")

    def _check_all_results(self, checked: bool) -> None:
        tbl = self.prot_res_table if self.result_tabs.currentIndex() == 1 else self.genome_res_table
        state = Qt.Checked if checked else Qt.Unchecked
        for r in range(tbl.rowCount()):
            it = tbl.item(r, 0)
            if it is not None:
                it.setCheckState(state)

    def _open_expanded_inspector(self) -> None:
        if self.result_tabs.currentIndex() == 0:
            row = self.genome_res_table.currentRow()
            if row < 0 or row >= len(self._genome_results):
                QMessageBox.information(self, "Select Row", "Select a genome result row to expand.")
                return
            rec = self._genome_results[row]
            acc = rec.get("primary_accession", "")
            summary_txt = ""
            try:
                ds = self.ctx.ncbi_manager.get_download_summary(acc)
                summary_txt = (
                    f"Pre-Download Check ({acc}): Est. {ds.get('estimated_mb', 0)} MB | "
                    f"Protein FASTA: {'YES' if ds.get('has_protein_fasta') else 'NO'} | "
                    f"GFF3: {'YES' if ds.get('has_gff3') else 'NO'}\n\n"
                )
            except Exception:
                pass
            pretty = summary_txt + json.dumps(rec.get("raw") or rec, indent=2, ensure_ascii=False)
            title = f"Genome Metadata — {acc}"
        else:
            row = self.prot_res_table.currentRow()
            if row < 0 or row >= len(self._protein_results):
                QMessageBox.information(self, "Select Row", "Select a protein result row to expand.")
                return
            rec = self._protein_results[row]
            pretty = json.dumps(rec, indent=2, ensure_ascii=False)
            title = f"Protein Record — {rec.get('wp_accession') or rec.get('protein_accession')}"

        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(740, 520)
        lay = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setProperty("class", "MonoCode")
        txt.setReadOnly(True)
        txt.setPlainText(pretty)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(dlg.accept)
        lay.addWidget(txt, 1)
        lay.addWidget(btn_close)
        dlg.exec()

    def _confirm_and_add_to_files(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return

        if self.result_tabs.currentIndex() == 1:
            sel_rows = [
                r for r in range(self.prot_res_table.rowCount())
                if self.prot_res_table.item(r, 0) and self.prot_res_table.item(r, 0).checkState() == Qt.Checked
            ]
            if not sel_rows:
                QMessageBox.information(self, "Select Proteins", "Check one or more protein rows to download & add.")
                return
            if QMessageBox.question(self, "Add Files Confirmation", f"Download and save {len(sel_rows)} protein record(s) to project files?") != QMessageBox.Yes:
                return
            items = [
                {
                    "wp_accession": self._protein_results[r].get("wp_accession") or "",
                    "protein_accession": self._protein_results[r].get("protein_accession") or "",
                    "assembly_accession": "",
                }
                for r in sel_rows
            ]
            self._set_busy(True, f"Downloading {len(items)} protein(s) via NCBI API...")

            def done_wp(res):
                self._set_busy(False, f"Downloaded {res['succeeded']}/{res['total']} protein(s).")
                self.files_added.emit()

            run_in_qthread(self, lambda _p: self.ctx.workflow_service.download_selected_wp_proteins(pid, items, False), done_wp, self._on_error)
            return

        sel_rows = [
            r for r in range(self.genome_res_table.rowCount())
            if self.genome_res_table.item(r, 0) and self.genome_res_table.item(r, 0).checkState() == Qt.Checked
        ]
        if not sel_rows:
            QMessageBox.information(self, "Select Genomes", "Check one or more genome rows first.")
            return

        prot_note = f"\n\nQueued proteins to auto-analyze: {', '.join(self._pending_proteins)}" if self._pending_proteins else ""
        if QMessageBox.question(self, "Confirm Add to Files", f"Add {len(sel_rows)} selected genome(s) to your project Files tab?{prot_note}") != QMessageBox.Yes:
            return

        added_ids: List[int] = []
        user_q = self.query_edit.text().strip()
        for r in sel_rows:
            rec = self._genome_results[r]
            _, asm = self.ctx.organism_service.register_organism_with_assembly(
                pid, user_q or rec["primary_accession"], rec, db_source=rec.get("db_source")
            )
            if asm.id is not None:
                added_ids.append(asm.id)

        self.ctx.repo.add_app_log("INFO", "search", f"Added {len(added_ids)} genome(s) to project Files.", project_id=pid)

        if self._pending_proteins and added_ids:
            fam_ids: List[int] = []
            for pname in self._pending_proteins:
                syns = self.ctx.protein_dictionary.get_synonyms(pname)
                fam = self.ctx.repo.upsert_protein_family(ProteinFamily(project_id=pid, name=pname, synonyms=syns))
                if fam.id is not None:
                    fam_ids.append(fam.id)
            self._pending_proteins = []
            self._set_busy(True, f"Running composite protein search on {len(added_ids)} newly added genome(s)...")

            def done_an(run):
                self._set_busy(False, f"Added & analyzed {run.completed_assemblies}/{run.total_assemblies} genome(s).")
                self.ctx.refresh_protein_dictionary()
                self.files_added.emit()

            run_in_qthread(
                self,
                lambda emit: self.ctx.workflow_service.run_protein_analysis(
                    pid, assembly_ids=added_ids, family_ids=fam_ids, incremental=False, auto_download_missing=True, on_progress=emit
                ),
                done_an,
                self._on_error,
            )
        else:
            self.status_lbl.setText(f"Added {len(added_ids)} genome(s) to Files.")
            self.files_added.emit()
