from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
from app.core.application import ApplicationContext


class AssembliesPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        t = QLabel("Assemblies")
        t.setStyleSheet("font-size: 20px; font-weight: 700;")
        btn = QPushButton("Refresh")
        btn.clicked.connect(self.refresh)
        top.addWidget(t)
        top.addStretch()
        top.addWidget(btn)
        layout.addLayout(top)
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(["Primary", "GenBank", "RefSeq", "Organism", "TaxID", "Level", "Size", "Submitter", "Download", "Analysis"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.refresh()

    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            self.table.setRowCount(0)
            return
        asms = self.ctx.repo.list_assemblies(pid)
        self.table.setRowCount(len(asms))
        for i, a in enumerate(asms):
            vals = [a.primary_accession, a.genbank_accession or "", a.refseq_accession or "", a.organism_name,
                    str(a.taxonomy_id or ""), a.assembly_level or "", str(a.genome_size or ""),
                    a.submitter or "", a.download_status.value, a.analysis_status.value]
            for j, v in enumerate(vals):
                self.table.setItem(i, j, QTableWidgetItem(v))
