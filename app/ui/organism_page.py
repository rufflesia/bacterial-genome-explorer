from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext
from app.ui.qt_worker import run_in_qthread


class OrganismPage(QWidget):
    data_updated = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._candidates: List[Dict[str, Any]] = []
        layout = QVBoxLayout(self)
        title = QLabel("Organisms & NCBI Assembly Search")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        box = QGroupBox("Add by Accession, Organism Name, or CSV/Excel")
        sl = QHBoxLayout(box)
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("GCA_000005845.2 or Escherichia coli")
        self.btn_search = QPushButton("Search NCBI")
        self.btn_search.clicked.connect(self._search)
        self.btn_batch = QPushButton("Import CSV / Excel")
        self.btn_batch.clicked.connect(self._batch)
        sl.addWidget(self.query_edit, 3)
        sl.addWidget(self.btn_search)
        sl.addWidget(self.btn_batch)
        layout.addWidget(box)

        btn_add = QPushButton("Add Selected Candidate to Project")
        btn_add.clicked.connect(self._add_selected)
        layout.addWidget(btn_add)

        self.cand_table = QTableWidget(0, 7)
        self.cand_table.setHorizontalHeaderLabels(["Accession", "RefSeq", "Organism", "TaxID", "Level", "Size", "Date"])
        self.cand_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.cand_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.cand_table)

        self.org_table = QTableWidget(0, 5)
        self.org_table.setHorizontalHeaderLabels(["User Input", "NCBI Official Name", "TaxID", "Strain", "Validation"])
        self.org_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.org_table)
        self.refresh()

    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            self.org_table.setRowCount(0)
            return
        orgs = self.ctx.repo.list_organisms(pid)
        self.org_table.setRowCount(len(orgs))
        for i, o in enumerate(orgs):
            for j, v in enumerate([o.user_input, o.official_name or "", str(o.taxonomy_id or ""), o.strain or "", o.validation_status]):
                self.org_table.setItem(i, j, QTableWidgetItem(v))

    def _search(self) -> None:
        q = self.query_edit.text().strip()
        if not q:
            return
        self.btn_search.setEnabled(False)
        def done(res):
            self.btn_search.setEnabled(True)
            self._candidates = res
            self.cand_table.setRowCount(len(res))
            for i, r in enumerate(res):
                for j, k in enumerate(["primary_accession", "refseq_accession", "organism_name", "taxonomy_id", "assembly_level", "genome_size", "release_date"]):
                    self.cand_table.setItem(i, j, QTableWidgetItem(str(r.get(k) or "")))
        run_in_qthread(self, lambda _p: self.ctx.organism_service.search_candidates(q), done, lambda e: (self.btn_search.setEnabled(True), QMessageBox.critical(self, "Error", e)))

    def _add_selected(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        for r in sorted({i.row() for i in self.cand_table.selectedIndexes()}):
            rec = self._candidates[r]
            self.ctx.organism_service.register_organism_with_assembly(pid, self.query_edit.text().strip() or rec["primary_accession"], rec)
        self.refresh()
        self.data_updated.emit()

    def _batch(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        f, _ = QFileDialog.getOpenFileName(self, "Batch Import", "", "CSV/Excel (*.csv *.xlsx *.xls)")
        if not f:
            return
        run_in_qthread(
            self, lambda _p: self.ctx.organism_service.import_batch(pid, Path(f)),
            lambda res: (self.refresh(), self.data_updated.emit(), QMessageBox.information(self, "Imported", f"Imported: {res['imported']}, Failed: {len(res['failed'])}")),
            lambda e: QMessageBox.critical(self, "Error", e),
        )
