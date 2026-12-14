from __future__ import annotations

from pathlib import Path
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext
from app.reporting.csv_exporter import export_project_to_csv_bundle
from app.reporting.excel_exporter import export_project_to_excel


class ResultsPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        top = QHBoxLayout()
        t = QLabel("Results & Reports")
        t.setProperty("class", "PageTitle")
        top.addWidget(t)
        top.addStretch()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search...")
        self.search_edit.textChanged.connect(self._filter)
        self.conf_combo = QComboBox()
        self.conf_combo.addItems(["All", "CONFIRMED", "HIGH_CONFIDENCE", "POSSIBLE", "ANNOTATION_ONLY", "ANALYSIS_FAILED"])
        self.conf_combo.currentTextChanged.connect(self._filter)
        btn_cols = QPushButton("Columns")
        btn_cols.setProperty("class", "SecondaryBtn")
        btn_cols.clicked.connect(self._cols)
        btn_csv = QPushButton("Export CSV")
        btn_csv.setProperty("class", "SecondaryBtn")
        btn_csv.clicked.connect(self._csv)
        btn_xlsx = QPushButton("Export Excel")
        btn_xlsx.clicked.connect(self._xlsx)
        for w in (self.search_edit, self.conf_combo, btn_cols, btn_csv, btn_xlsx):
            top.addWidget(w)
        layout.addLayout(top)

        self.tabs = QTabWidget()
        self.org_table = QTableWidget(0, 8)
        self.org_table.setHorizontalHeaderLabels([
            "Organism", "Taxonomy ID", "Assembly", "Genome Size",
            "Total Proteins", "Total WP IDs", "Download Status", "Analysis Status",
        ])
        self.org_table.verticalHeader().setVisible(False)
        self.org_table.setSortingEnabled(True)
        self.org_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)

        self.prot_table = QTableWidget(0, 11)
        self.prot_table.setHorizontalHeaderLabels([
            "Family", "Protein Name", "Accession", "WP Accession", "Gene",
            "Length", "Method", "Identity", "Coverage", "E-value", "Confidence",
        ])
        self.prot_table.verticalHeader().setVisible(False)
        self.prot_table.setSortingEnabled(True)
        self.prot_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)

        self.val_table = QTableWidget(0, 6)
        self.val_table.setHorizontalHeaderLabels(["User Input", "NCBI Official Name", "TaxID", "Accession", "Status", "Details"])
        self.val_table.verticalHeader().setVisible(False)
        self.val_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)

        self.err_table = QTableWidget(0, 5)
        self.err_table.setHorizontalHeaderLabels(["Timestamp", "Stage", "Entity", "Type", "Message"])
        self.err_table.verticalHeader().setVisible(False)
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
            vals = [
                m.family_name, m.protein_name, m.protein_accession, m.wp_accession or "", m.gene_name or "",
                str(m.protein_length), m.match_method.value,
                "" if m.identity is None else f"{m.identity:.1f}",
                "" if m.coverage is None else f"{m.coverage:.1f}",
                "" if m.evalue is None else f"{m.evalue:.2e}",
                m.confidence.value,
            ]
            for j, v in enumerate(vals):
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

    def _active_table(self) -> QTableWidget:
        return [self.org_table, self.prot_table, self.val_table, self.err_table][self.tabs.currentIndex()]

    def _filter(self) -> None:
        q = self.search_edit.text().strip().lower()
        conf = self.conf_combo.currentText()
        for tbl in (self.org_table, self.prot_table, self.val_table, self.err_table):
            for r in range(tbl.rowCount()):
                txt = " ".join((tbl.item(r, c).text() if tbl.item(r, c) else "") for c in range(tbl.columnCount())).lower()
                ok = (not q or q in txt) and (tbl is not self.prot_table or conf == "All" or (tbl.item(r, 10) and tbl.item(r, 10).text() == conf))
                tbl.setRowHidden(r, not ok)

    def _cols(self) -> None:
        tbl = self._active_table()
        menu = QMenu(self)
        for c in range(tbl.columnCount()):
            act = menu.addAction(tbl.horizontalHeaderItem(c).text())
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
