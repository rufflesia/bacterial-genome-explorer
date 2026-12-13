from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QGroupBox, QLabel, QMessageBox, QProgressBar, QPushButton, QTextEdit, QVBoxLayout, QWidget
from app.core.application import ApplicationContext
from app.ui.qt_worker import run_in_qthread


class AnalysisPage(QWidget):
    analysis_finished = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        t = QLabel("Protein Family Analysis")
        t.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(t)
        box = QGroupBox("Analysis Levels")
        bl = QVBoxLayout(box)
        self.chk_annot = QCheckBox("Level A: Annotation Search (ANNOTATION_ONLY)")
        self.chk_annot.setChecked(True)
        self.chk_blast = QCheckBox("Level B: Local BLASTp")
        self.chk_hmmer = QCheckBox("Level C: Local HMMER")
        self.chk_incr = QCheckBox("Incremental Mode")
        self.chk_incr.setChecked(True)
        for c in (self.chk_annot, self.chk_blast, self.chk_hmmer, self.chk_incr):
            bl.addWidget(c)
        layout.addWidget(box)
        self.btn_run = QPushButton("Run Analysis")
        self.btn_run.clicked.connect(self._run)
        self.progress = QProgressBar()
        self.status_lbl = QLabel("Idle")
        self.log = QTextEdit(); self.log.setReadOnly(True)
        for w in (self.btn_run, self.progress, self.status_lbl, self.log):
            layout.addWidget(w)

    def _run(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        self.btn_run.setEnabled(False)
        run_in_qthread(
            self,
            lambda emit: self.ctx.workflow_service.run_protein_analysis(
                pid, self.chk_annot.isChecked(), self.chk_blast.isChecked(),
                self.chk_hmmer.isChecked(), self.chk_incr.isChecked(), on_progress=emit,
            ),
            on_finished=lambda r: (self.btn_run.setEnabled(True), self.progress.setValue(100), self.log.append(f"Run #{r.id}: {r.status.value}"), self.analysis_finished.emit()),
            on_error=lambda e: (self.btn_run.setEnabled(True), QMessageBox.critical(self, "Error", e)),
            on_progress=lambda pct, msg: (self.progress.setValue(int(pct)), self.status_lbl.setText(msg)),
        )
