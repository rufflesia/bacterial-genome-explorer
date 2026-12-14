from __future__ import annotations

import json
from pathlib import Path
from PySide6.QtWidgets import (
    QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext
from app.domain.models.entities import ProteinFamily


class ProteinPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        t = QLabel("Protein Families & Synonyms")
        t.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(t)

        box = QGroupBox("Configure Protein Family")
        form = QFormLayout(box)
        self.name_edit, self.syn_edit, self.ref_edit, self.hmm_edit = QLineEdit(), QLineEdit(), QLineEdit(), QLineEdit()
        self.id_spin, self.cov_spin = QDoubleSpinBox(), QDoubleSpinBox()
        self.id_spin.setRange(0, 100); self.id_spin.setValue(40.0)
        self.cov_spin.setRange(0, 100); self.cov_spin.setValue(60.0)
        form.addRow("Family Name:", self.name_edit)
        form.addRow("Synonyms (comma-separated):", self.syn_edit)
        form.addRow("Reference FASTA:", self.ref_edit)
        form.addRow("HMM Profile:", self.hmm_edit)
        form.addRow("Min Identity %:", self.id_spin)
        form.addRow("Min Coverage %:", self.cov_spin)
        row = QHBoxLayout()
        btn_save = QPushButton("Save Family")
        btn_save.clicked.connect(self._save)
        btn_def = QPushButton("Load Defaults (PspA, PspC, Ply, PsaA)")
        btn_def.clicked.connect(self._load_defaults)
        row.addWidget(btn_save); row.addWidget(btn_def); row.addStretch()
        form.addRow(row)
        layout.addWidget(box)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Family", "Synonyms", "E-value", "Min Id %", "Min Cov %", "Refs"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.refresh()

    def _save(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid or not self.name_edit.text().strip():
            return
        self.ctx.repo.upsert_protein_family(ProteinFamily(
            project_id=pid, name=self.name_edit.text().strip(),
            synonyms=[s.strip() for s in self.syn_edit.text().split(",") if s.strip()],
            reference_fasta=self.ref_edit.text().strip() or None,
            hmm_profile_path=self.hmm_edit.text().strip() or None,
            evalue_threshold=self.ctx.config.blast_evalue,
            identity_threshold=self.id_spin.value(), coverage_threshold=self.cov_spin.value(),
        ))
        self.name_edit.clear(); self.syn_edit.clear(); self.refresh()

    def _load_defaults(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        p = Path(__file__).parent.parent / "resources" / "defaults" / "default_protein_families.json"
        if p.exists():
            for item in json.loads(p.read_text(encoding="utf-8")):
                self.ctx.repo.upsert_protein_family(ProteinFamily(project_id=pid, **item))
            self.refresh()

    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            self.table.setRowCount(0)
            return
        fams = self.ctx.repo.list_protein_families(pid)
        self.table.setRowCount(len(fams))
        for i, f in enumerate(fams):
            vals = [f.name, ", ".join(f.synonyms), f"{f.evalue_threshold:.1e}", f"{f.identity_threshold:.1f}",
                    f"{f.coverage_threshold:.1f}", " | ".join(x for x in (f.reference_fasta, f.hmm_profile_path) if x) or "Annotation"]
            for j, v in enumerate(vals):
                self.table.setItem(i, j, QTableWidgetItem(v))
