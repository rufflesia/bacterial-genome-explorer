from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext


class SettingsPage(QWidget):
    settings_saved = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        cfg = ctx.config

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(10)

        top = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        t = QLabel("Settings")
        t.setProperty("class", "PageTitle")
        sub = QLabel("Configure NCBI credentials, storage paths, analysis thresholds, and appearance.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(t)
        t_col.addWidget(sub)
        top.addLayout(t_col, 1)

        btn = QPushButton("Save Settings")
        btn.setProperty("class", "SuccessBtn")
        btn.clicked.connect(self._save)
        top.addWidget(btn)
        outer.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 0, 6, 0)
        b_lay.setSpacing(10)

        # Card 1: NCBI & Storage
        c1 = QFrame()
        c1.setProperty("class", "Card")
        f1 = QFormLayout(c1)
        f1.setSpacing(8)
        self.api_key = QLineEdit(ctx.config_manager.get_ncbi_api_key())
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Optional NCBI API key (10 req/s)")
        self.email = QLineEdit(cfg.ncbi_email)
        self.dl_dir = QLineEdit(cfg.downloads_dir)
        self.db_path = QLineEdit(cfg.db_path)
        f1.addRow("NCBI API Key:", self.api_key)
        f1.addRow("NCBI Contact Email:", self.email)
        f1.addRow("Downloads Folder:", self.dl_dir)
        f1.addRow("SQLite DB Path:", self.db_path)
        b_lay.addWidget(c1)

        # Card 2: Network & Thresholds
        c2 = QFrame()
        c2.setProperty("class", "Card")
        f2 = QFormLayout(c2)
        f2.setSpacing(8)
        self.conc = QSpinBox(); self.conc.setRange(1, 10); self.conc.setValue(cfg.max_concurrent_downloads)
        self.retry = QSpinBox(); self.retry.setRange(0, 10); self.retry.setValue(cfg.retry_count)
        self.timeout = QSpinBox(); self.timeout.setRange(5, 600); self.timeout.setValue(cfg.timeout_seconds)
        self.blast_e = QLineEdit(str(cfg.blast_evalue))
        self.blast_id = QDoubleSpinBox(); self.blast_id.setRange(0, 100); self.blast_id.setValue(cfg.blast_min_identity)
        self.blast_cov = QDoubleSpinBox(); self.blast_cov.setRange(0, 100); self.blast_cov.setValue(cfg.blast_min_coverage)
        self.hmmer_e = QLineEdit(str(cfg.hmmer_evalue))
        f2.addRow("Max Concurrent Downloads:", self.conc)
        f2.addRow("Retries:", self.retry)
        f2.addRow("Timeout (seconds):", self.timeout)
        f2.addRow("BLASTp E-value:", self.blast_e)
        f2.addRow("BLASTp Min Identity %:", self.blast_id)
        f2.addRow("BLASTp Min Coverage %:", self.blast_cov)
        f2.addRow("HMMER E-value:", self.hmmer_e)
        b_lay.addWidget(c2)

        # Card 3: Appearance
        c3 = QFrame()
        c3.setProperty("class", "Card")
        f3 = QFormLayout(c3)
        f3.setSpacing(8)
        self.theme = QComboBox(); self.theme.addItems(["dark", "light"]); self.theme.setCurrentText(cfg.theme)
        self.lang = QComboBox(); self.lang.addItems(["en", "tr"]); self.lang.setCurrentText(cfg.language)
        self.auto_upd = QCheckBox("Automatically check for updates"); self.auto_upd.setChecked(cfg.auto_update_check)
        f3.addRow("Theme:", self.theme)
        f3.addRow("Language:", self.lang)
        f3.addRow("", self.auto_upd)
        b_lay.addWidget(c3)
        b_lay.addStretch()

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

    def _save(self) -> None:
        cfg = self.ctx.config
        try:
            cfg.ncbi_email = self.email.text().strip()
            cfg.downloads_dir = self.dl_dir.text().strip()
            cfg.db_path = self.db_path.text().strip()
            cfg.max_concurrent_downloads = self.conc.value()
            cfg.retry_count = self.retry.value()
            cfg.timeout_seconds = self.timeout.value()
            cfg.blast_evalue = float(self.blast_e.text())
            cfg.blast_min_identity = self.blast_id.value()
            cfg.blast_min_coverage = self.blast_cov.value()
            cfg.hmmer_evalue = float(self.hmmer_e.text())
            cfg.auto_update_check = self.auto_upd.isChecked()
            cfg.theme = self.theme.currentText()
            cfg.language = self.lang.currentText()
            self.ctx.config_manager.set_ncbi_api_key(self.api_key.text().strip())
            self.ctx.config_manager.save(cfg)
            self.settings_saved.emit()
            QMessageBox.information(self, "Saved", "Settings updated.")
        except Exception as exc:
            QMessageBox.critical(self, "Invalid Setting", str(exc))
