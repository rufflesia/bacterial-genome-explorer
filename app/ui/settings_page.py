from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext


class SettingsPage(QWidget):
    settings_saved = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        cfg = ctx.config
        layout = QVBoxLayout(self)
        t = QLabel("Settings"); t.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(t)
        form = QFormLayout()
        self.api_key = QLineEdit(ctx.config_manager.get_ncbi_api_key()); self.api_key.setEchoMode(QLineEdit.Password)
        self.email = QLineEdit(cfg.ncbi_email)
        self.dl_dir = QLineEdit(cfg.downloads_dir)
        self.db_path = QLineEdit(cfg.db_path)
        self.conc = QSpinBox(); self.conc.setRange(1, 10); self.conc.setValue(cfg.max_concurrent_downloads)
        self.retry = QSpinBox(); self.retry.setRange(0, 10); self.retry.setValue(cfg.retry_count)
        self.timeout = QSpinBox(); self.timeout.setRange(5, 600); self.timeout.setValue(cfg.timeout_seconds)
        self.blast_e = QLineEdit(str(cfg.blast_evalue))
        self.blast_id = QDoubleSpinBox(); self.blast_id.setRange(0, 100); self.blast_id.setValue(cfg.blast_min_identity)
        self.blast_cov = QDoubleSpinBox(); self.blast_cov.setRange(0, 100); self.blast_cov.setValue(cfg.blast_min_coverage)
        self.hmmer_e = QLineEdit(str(cfg.hmmer_evalue))
        self.auto_upd = QCheckBox("Auto-check updates"); self.auto_upd.setChecked(cfg.auto_update_check)
        self.theme = QComboBox(); self.theme.addItems(["dark", "light"]); self.theme.setCurrentText(cfg.theme)
        self.lang = QComboBox(); self.lang.addItems(["en", "tr"]); self.lang.setCurrentText(cfg.language)
        for lbl, w in [
            ("NCBI API Key:", self.api_key), ("NCBI Email:", self.email), ("Downloads Dir:", self.dl_dir),
            ("SQLite DB Path:", self.db_path), ("Max Concurrent Downloads:", self.conc), ("Retries:", self.retry),
            ("Timeout (s):", self.timeout), ("BLAST E-value:", self.blast_e), ("BLAST Min Identity %:", self.blast_id),
            ("BLAST Min Coverage %:", self.blast_cov), ("HMMER E-value:", self.hmmer_e), ("Theme:", self.theme), ("Language:", self.lang),
        ]:
            form.addRow(lbl, w)
        form.addRow(self.auto_upd)
        layout.addLayout(form)
        btn = QPushButton("Save Settings"); btn.clicked.connect(self._save)
        layout.addWidget(btn); layout.addStretch()

    def _save(self) -> None:
        cfg = self.ctx.config
        cfg.ncbi_email, cfg.downloads_dir, cfg.db_path = self.email.text().strip(), self.dl_dir.text().strip(), self.db_path.text().strip()
        cfg.max_concurrent_downloads, cfg.retry_count, cfg.timeout_seconds = self.conc.value(), self.retry.value(), self.timeout.value()
        cfg.blast_evalue, cfg.blast_min_identity, cfg.blast_min_coverage = float(self.blast_e.text()), self.blast_id.value(), self.blast_cov.value()
        cfg.hmmer_evalue, cfg.auto_update_check, cfg.theme, cfg.language = float(self.hmmer_e.text()), self.auto_upd.isChecked(), self.theme.currentText(), self.lang.currentText()
        self.ctx.config_manager.set_ncbi_api_key(self.api_key.text().strip())
        self.ctx.config_manager.save(cfg)
        self.settings_saved.emit()
        QMessageBox.information(self, "Saved", "Settings updated.")
