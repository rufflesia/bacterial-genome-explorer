from __future__ import annotations

from pathlib import Path
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget
from app.core.application import ApplicationContext
from app.reporting.csv_exporter import export_project_to_csv_bundle
from app.reporting.excel_exporter import export_project_to_excel


class ReportsPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        t = QLabel("Reports"); t.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(t)
        row = QHBoxLayout()
        b1 = QPushButton("Generate Bacterial_Genome_Analysis.xlsx"); b1.clicked.connect(self._xlsx)
        b2 = QPushButton("Generate UTF-8-SIG CSV Bundle"); b2.clicked.connect(self._csv)
        row.addWidget(b1); row.addWidget(b2); row.addStretch()
        layout.addLayout(row)
        self.log = QTextEdit(); self.log.setReadOnly(True)
        layout.addWidget(self.log)

    def _xlsx(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid: return
        out, _ = QFileDialog.getSaveFileName(self, "Save Excel", str(Path(self.ctx.config.reports_dir) / "Bacterial_Genome_Analysis.xlsx"), "Excel (*.xlsx)")
        if out: self.log.append(f"Generated: {export_project_to_excel(self.ctx.repo, pid, Path(out))}")

    def _csv(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid: return
        d = QFileDialog.getExistingDirectory(self, "Select Folder", self.ctx.config.reports_dir)
        if d:
            for k, p in export_project_to_csv_bundle(self.ctx.repo, pid, Path(d)).items():
                self.log.append(f"Generated ({k}): {p}")
