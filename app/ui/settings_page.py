from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext
from app.domain.models.entities import DownloadEngineMode
from app.ui.tools_page import ToolsPage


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
        sub = QLabel("Essential NCBI, workspace, analysis thresholds, and component tool settings.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(t)
        t_col.addWidget(sub)
        top.addLayout(t_col, 1)

        btn_wiz = QPushButton("Setup Wizard")
        btn_wiz.setProperty("class", "SecondaryBtn")
        btn_wiz.clicked.connect(self._open_wizard)
        btn_tools = QPushButton("Manage CLI Tools...")
        btn_tools.setProperty("class", "SecondaryBtn")
        btn_tools.clicked.connect(self._open_tools_dialog)
        btn_save = QPushButton("Save Settings")
        btn_save.setProperty("class", "SuccessBtn")
        btn_save.clicked.connect(self._save)

        for b in (btn_wiz, btn_tools, btn_save):
            top.addWidget(b)
        outer.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 0, 6, 0)
        b_lay.setSpacing(10)

        # Card 1: NCBI & Database Defaults
        c1 = QFrame()
        c1.setProperty("class", "Card")
        f1 = QFormLayout(c1)
        f1.setSpacing(8)
        self.api_key = QLineEdit(ctx.config_manager.get_ncbi_api_key())
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Optional free NCBI API key (increases limit to 10 req/s)")
        self.email = QLineEdit(cfg.ncbi_email)
        self.default_db = QComboBox()
        self.default_db.addItems(["RefSeq", "GenBank"])
        self.default_db.setCurrentText(cfg.default_database)
        self.engine_combo = QComboBox()
        self.engine_combo.addItems(["automatic", "cli", "api"])
        self.engine_combo.setCurrentText(cfg.download_engine.value)
        f1.addRow("NCBI API Key:", self.api_key)
        f1.addRow("NCBI Contact Email:", self.email)
        f1.addRow("Default Database:", self.default_db)
        f1.addRow("Download Engine:", self.engine_combo)
        b_lay.addWidget(c1)

        # Card 2: Analysis Thresholds
        c2 = QFrame()
        c2.setProperty("class", "Card")
        f2 = QFormLayout(c2)
        f2.setSpacing(8)
        self.blast_e = QLineEdit(str(cfg.blast_evalue))
        self.blast_id = QDoubleSpinBox(); self.blast_id.setRange(0, 100); self.blast_id.setValue(cfg.blast_min_identity)
        self.blast_cov = QDoubleSpinBox(); self.blast_cov.setRange(0, 100); self.blast_cov.setValue(cfg.blast_min_coverage)
        self.hmmer_e = QLineEdit(str(cfg.hmmer_evalue))
        f2.addRow("BLASTp E-value Threshold:", self.blast_e)
        f2.addRow("BLASTp Min Identity (%):", self.blast_id)
        f2.addRow("BLASTp Min Coverage (%):", self.blast_cov)
        f2.addRow("HMMER E-value Threshold:", self.hmmer_e)
        b_lay.addWidget(c2)

        # Card 3: Workspace, Appearance & Logs
        c3 = QFrame()
        c3.setProperty("class", "Card")
        f3 = QFormLayout(c3)
        f3.setSpacing(8)
        ws_row = QHBoxLayout()
        self.dl_dir = QLineEdit(cfg.downloads_dir)
        btn_br = QPushButton("Browse")
        btn_br.setProperty("class", "SecondaryBtn")
        btn_br.clicked.connect(self._browse_dl)
        ws_row.addWidget(self.dl_dir, 1)
        ws_row.addWidget(btn_br)
        self.timeout = QSpinBox(); self.timeout.setRange(10, 600); self.timeout.setValue(cfg.timeout_seconds)
        self.log_limit = QSpinBox(); self.log_limit.setRange(100, 50000); self.log_limit.setSingleStep(500); self.log_limit.setValue(cfg.log_max_entries)
        self.theme = QComboBox(); self.theme.addItems(["dark", "light"]); self.theme.setCurrentText(cfg.theme)
        f3.addRow("Downloads Folder:", ws_row)
        f3.addRow("HTTP Timeout (sec):", self.timeout)
        f3.addRow("Max Stored Log Entries:", self.log_limit)
        f3.addRow("Theme:", self.theme)
        b_lay.addWidget(c3)
        b_lay.addStretch()

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

    def _browse_dl(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Downloads Folder", self.dl_dir.text())
        if d:
            self.dl_dir.setText(d)

    def _open_wizard(self) -> None:
        from app.ui.setup_wizard import SetupWizard
        SetupWizard(self.ctx, self).exec()

    def _open_tools_dialog(self) -> None:
        from PySide6.QtWidgets import QDialog
        dlg = QDialog(self)
        dlg.setWindowTitle("Bioinformatics CLI Tools")
        dlg.resize(780, 440)
        lay = QVBoxLayout(dlg)
        lay.addWidget(ToolsPage(self.ctx, dlg))
        dlg.exec()

    def _save(self) -> None:
        cfg = self.ctx.config
        try:
            cfg.ncbi_email = self.email.text().strip()
            cfg.default_database = self.default_db.currentText()
            cfg.download_engine = DownloadEngineMode(self.engine_combo.currentText())
            cfg.downloads_dir = self.dl_dir.text().strip()
            cfg.timeout_seconds = self.timeout.value()
            cfg.log_max_entries = self.log_limit.value()
            cfg.blast_evalue = float(self.blast_e.text())
            cfg.blast_min_identity = self.blast_id.value()
            cfg.blast_min_coverage = self.blast_cov.value()
            cfg.hmmer_evalue = float(self.hmmer_e.text())
            cfg.theme = self.theme.currentText()
            self.ctx.config_manager.set_ncbi_api_key(self.api_key.text().strip())
            self.ctx.config_manager.save(cfg)
            self.ctx.repo.add_app_log("INFO", "settings", "Settings saved.", project_id=self.ctx.project_service.active_project_id)
            self.settings_saved.emit()
            QMessageBox.information(self, "Saved", "Settings updated.")
        except Exception as exc:
            QMessageBox.critical(self, "Invalid Setting", str(exc))
