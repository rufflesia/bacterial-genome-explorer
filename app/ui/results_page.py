from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
    QProgressBar, QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.reporting.csv_exporter import export_project_to_csv_bundle
from app.reporting.excel_exporter import export_project_to_excel
from app.ui.qt_worker import run_in_qthread


class ResultsPage(QWidget):
    results_updated = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(6)
        t = QLabel("Results & Reports")
        t.setProperty("class", "PageTitle")
        top.addWidget(t)
        top.addStretch()

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter...")
        self.search_edit.setMaximumWidth(210)
        self.search_edit.textChanged.connect(self._filter)

        self.conf_combo = QComboBox()
        self.conf_combo.addItems(["All", "CONFIRMED", "HIGH_CONFIDENCE", "POSSIBLE", "ANNOTATION_ONLY", "ANALYSIS_FAILED"])
        self.conf_combo.currentTextChanged.connect(self._filter)

        self.btn_dl_wp = QPushButton("Download Selected WP_")
        self.btn_dl_wp.setProperty("class", "SuccessBtn")
        wp_menu = QMenu(self)
        act_gene = wp_menu.addAction("Protein FASTA + Coding Gene DNA (.faa + .fna via WP_ API)")
        act_genome = wp_menu.addAction("Protein + Coding DNA + Full Genome (via WP_ API)")
        act_gene.triggered.connect(lambda: self._download_selected_wp(include_full_genome=False))
        act_genome.triggered.connect(lambda: self._download_selected_wp(include_full_genome=True))
        self.btn_dl_wp.setMenu(wp_menu)

        btn_cols = QPushButton("Columns")
        btn_cols.setProperty("class", "SecondaryBtn")
        btn_cols.clicked.connect(self._cols)
        btn_csv = QPushButton("CSV")
        btn_csv.setProperty("class", "SecondaryBtn")
        btn_csv.clicked.connect(self._csv)
        btn_xlsx = QPushButton("Excel")
        btn_xlsx.clicked.connect(self._xlsx)

        for w in (self.search_edit, self.conf_combo, self.btn_dl_wp, btn_cols, btn_csv, btn_xlsx):
            top.addWidget(w)
        layout.addLayout(top)

        prog_row = QHBoxLayout()
        self.status_lbl = QLabel("Check any protein row in 'By Protein Match' to download its WP_ protein, coding DNA, or genome.")
        self.status_lbl.setProperty("class", "MutedText")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(180)
        self.progress.setVisible(False)
        prog_row.addWidget(self.status_lbl, 1)
        prog_row.addWidget(self.progress)
        layout.addLayout(prog_row)

        self.tabs = QTabWidget()
        self.org_table = QTableWidget(0, 8)
        self.org_table.setHorizontalHeaderLabels([
            "Organism", "Taxonomy ID", "Assembly", "Genome Size",
            "Total Proteins", "Total WP IDs", "Download Status", "Analysis Status",
        ])
        self.org_table.verticalHeader().setVisible(False)
        self.org_table.verticalHeader().setDefaultSectionSize(26)
        self.org_table.setAlternatingRowColors(True)
        self.org_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.org_table.setSortingEnabled(True)
        self.org_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)

        self.prot_table = QTableWidget(0, 12)
        self.prot_table.setHorizontalHeaderLabels([
            "", "Family", "Protein Name", "Accession", "WP Accession", "Gene",
            "Length", "Method", "Identity", "Coverage", "E-value", "Confidence",
        ])
        self.prot_table.verticalHeader().setVisible(False)
        self.prot_table.verticalHeader().setDefaultSectionSize(26)
        self.prot_table.setAlternatingRowColors(True)
        self.prot_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.prot_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.prot_table.setSortingEnabled(True)
        self.prot_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.prot_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)

        self.val_table = QTableWidget(0, 6)
        self.val_table.setHorizontalHeaderLabels(["User Input", "NCBI Official Name", "TaxID", "Accession", "Status", "Details"])
        self.val_table.verticalHeader().setVisible(False)
        self.val_table.verticalHeader().setDefaultSectionSize(26)
        self.val_table.setAlternatingRowColors(True)
        self.val_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.val_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)

        self.err_table = QTableWidget(0, 5)
        self.err_table.setHorizontalHeaderLabels(["Timestamp", "Stage", "Entity", "Type", "Message"])
        self.err_table.verticalHeader().setVisible(False)
        self.err_table.verticalHeader().setDefaultSectionSize(26)
        self.err_table.setAlternatingRowColors(True)
        self.err_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.err_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)

        self.tabs.addTab(self.org_table, "By Organism")
        self.tabs.addTab(self.prot_table, "By Protein Match")
        self.tabs.addTab(self.val_table, "Validation")
        self.tabs.addTab(self.err_table, "Errors")
        layout.addWidget(self.tabs, 1)
        self.refresh()

    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            for t in (self.org_table, self.prot_table, self.val_table, self.err_table):
                t.setRowCount(0)
            return

        asms = self.ctx.repo.list_assemblies(pid)
        asm_map = {a.id: a for a in asms if a.id is not None}

        self.org_table.setSortingEnabled(False)
        rows = self.ctx.repo.get_organism_summary_rows(pid)
        self.org_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, v in enumerate([
                r["organism"], str(r["taxonomy_id"] or ""), r["assembly"], str(r["genome_size"] or 0),
                str(r["total_proteins"]), str(r["total_wp_ids"]), r["download_status"], r["analysis_status"],
            ]):
                self.org_table.setItem(i, j, QTableWidgetItem(v))
        self.org_table.setSortingEnabled(True)

        self.prot_table.setSortingEnabled(False)
        matches = self.ctx.repo.list_protein_matches(pid)
        self.prot_table.setRowCount(len(matches))
        for i, m in enumerate(matches):
            asm = asm_map.get(m.assembly_id)
            pref_asm = (asm.refseq_accession or asm.primary_accession) if asm else ""
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Unchecked)
            chk.setData(Qt.UserRole, {
                "wp_accession": m.wp_accession or "",
                "protein_accession": m.protein_accession,
                "assembly_accession": pref_asm,
                "assembly_id": str(m.assembly_id),
            })
            self.prot_table.setItem(i, 0, chk)
            vals = [
                m.family_name, m.protein_name, m.protein_accession, m.wp_accession or "", m.gene_name or "",
                str(m.protein_length), m.match_method.value,
                "" if m.identity is None else f"{m.identity:.1f}",
                "" if m.coverage is None else f"{m.coverage:.1f}",
                "" if m.evalue is None else f"{m.evalue:.2e}",
                m.confidence.value,
            ]
            for j, v in enumerate(vals, start=1):
                self.prot_table.setItem(i, j, QTableWidgetItem(v))
        self.prot_table.setSortingEnabled(True)

        vals_list = self.ctx.repo.list_validation_results(pid)
        self.val_table.setRowCount(len(vals_list))
        for i, v in enumerate(vals_list):
            row_vals = [v.user_input, v.ncbi_organism_name or "", str(v.taxonomy_id or ""), v.accession or "", "MATCH" if v.is_match else "MISMATCH", v.details]
            for j, val in enumerate(row_vals):
                item = QTableWidgetItem(val)
                if j == 4:
                    item.setForeground(QColor("#34D399" if v.is_match else "#F87171"))
                self.val_table.setItem(i, j, item)

        errs = self.ctx.repo.list_errors(pid)
        self.err_table.setRowCount(len(errs))
        for i, e in enumerate(errs):
            for j, k in enumerate(["created_at", "stage", "entity_ref", "error_type", "message"]):
                self.err_table.setItem(i, j, QTableWidgetItem(str(e.get(k) or "")))

        self._filter()

    def _download_selected_wp(self, include_full_genome: bool = False) -> None:
        if self._busy:
            return
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        items: List[Dict[str, str]] = []
        for r in range(self.prot_table.rowCount()):
            chk = self.prot_table.item(r, 0)
            if chk is not None and chk.checkState() == Qt.Checked and isinstance(chk.data(Qt.UserRole), dict):
                items.append(chk.data(Qt.UserRole))
        if not items:
            for r in sorted({idx.row() for idx in self.prot_table.selectedIndexes()}):
                chk = self.prot_table.item(r, 0)
                if chk is not None and isinstance(chk.data(Qt.UserRole), dict):
                    items.append(chk.data(Qt.UserRole))
        if not items:
            self.tabs.setCurrentIndex(1)
            QMessageBox.information(self, "Select Proteins", "Check one or more rows in 'By Protein Match' first.")
            return

        self._busy = True
        self.btn_dl_wp.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.status_lbl.setText(f"Downloading {len(items)} WP_ protein package(s) from NCBI...")

        def work(emit_prog):
            return self.ctx.workflow_service.download_selected_wp_proteins(
                project_id=pid,
                items=items,
                include_full_genome=include_full_genome,
                on_progress=emit_prog,
            )

        def done(res: Dict[str, Any]):
            self._busy = False
            self.btn_dl_wp.setEnabled(True)
            self.progress.setVisible(False)
            self.status_lbl.setText(f"WP_ download finished: {res['succeeded']}/{res['total']} succeeded.")
            self.results_updated.emit()
            if res["succeeded"] > 0:
                first_dir = res["saved_dirs"][0]
                box = QMessageBox(self)
                box.setWindowTitle("WP_ Download Complete")
                box.setText(f"Downloaded {res['succeeded']} protein package(s).\n\nFolder:\n{Path(first_dir).parent}")
                btn_open = box.addButton("Show in Folder", QMessageBox.ActionRole)
                box.addButton(QMessageBox.Ok)
                box.exec()
                if box.clickedButton() == btn_open:
                    reveal_in_file_manager(first_dir)
            elif res.get("errors"):
                QMessageBox.warning(self, "WP_ Download Failed", "\n".join(res["errors"]))

        def err(msg: str):
            self._busy = False
            self.btn_dl_wp.setEnabled(True)
            self.progress.setVisible(False)
            self.status_lbl.setText(f"Error: {msg}")
            QMessageBox.critical(self, "WP_ Download Error", msg)

        run_in_qthread(
            self,
            work,
            done,
            err,
            on_progress=lambda pct, msg: (self.progress.setValue(int(pct)), self.status_lbl.setText(msg)),
        )

    def _active_table(self) -> QTableWidget:
        return [self.org_table, self.prot_table, self.val_table, self.err_table][self.tabs.currentIndex()]

    def _filter(self) -> None:
        q = self.search_edit.text().strip().lower()
        conf = self.conf_combo.currentText()
        for tbl in (self.org_table, self.prot_table, self.val_table, self.err_table):
            for r in range(tbl.rowCount()):
                txt = " ".join((tbl.item(r, c).text() if tbl.item(r, c) else "") for c in range(tbl.columnCount())).lower()
                ok = (not q or q in txt) and (tbl is not self.prot_table or conf == "All" or (tbl.item(r, 11) and tbl.item(r, 11).text() == conf))
                tbl.setRowHidden(r, not ok)

    def _cols(self) -> None:
        tbl = self._active_table()
        menu = QMenu(self)
        for c in range(tbl.columnCount()):
            hdr = tbl.horizontalHeaderItem(c).text() or "Select"
            act = menu.addAction(hdr)
            act.setCheckable(True)
            act.setChecked(not tbl.isColumnHidden(c))
            act.toggled.connect(lambda ch, col=c, t=tbl: t.setColumnHidden(col, not ch))
        menu.exec(self.cursor().pos())

    def _xlsx(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        out, _ = QFileDialog.getSaveFileName(self, "Save Excel", str(Path(self.ctx.config.reports_dir) / "Bacterial_Genome_Analysis.xlsx"), "Excel (*.xlsx)")
        if out:
            export_project_to_excel(self.ctx.repo, pid, Path(out))
            QMessageBox.information(self, "Saved", out)

    def _csv(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        d = QFileDialog.getExistingDirectory(self, "CSV Folder", self.ctx.config.reports_dir)
        if d:
            export_project_to_csv_bundle(self.ctx.repo, pid, Path(d))
            QMessageBox.information(self, "Saved", d)
