from __future__ import annotations

from pathlib import Path
from typing import Optional
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWizard, QWizardPage,
)
from app.core.application import ApplicationContext
from app.infrastructure.tools.system_probe import SystemReport, probe_system
from app.ui.qt_worker import run_in_qthread


class SetupWizard(QWizard):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.system_report: Optional[SystemReport] = None
        self.setWindowTitle("Bacterial Genome Explorer — Setup Wizard")
        self.setWizardStyle(QWizard.ModernStyle)
        self.resize(780, 560)

        self.page_welcome = WelcomePage(ctx)
        self.page_os = OSDetectionPage(self)
        self.page_req = RequirementsPage(self)
        self.page_storage = StorageLocationPage(self)
        self.page_comp = ComponentSelectionPage(self)
        self.page_ncbi = NCBIToolsInstallPage(self)
        self.page_opt = OptionalToolsInstallPage(self)
        self.page_net = NetworkTestPage(self)
        self.page_verify = VerificationPage(self)
        self.page_done = CompletionPage(self)

        for p in [
            self.page_welcome, self.page_os, self.page_req, self.page_storage, self.page_comp,
            self.page_ncbi, self.page_opt, self.page_net, self.page_verify, self.page_done,
        ]:
            self.addPage(p)

    def refresh_probe(self, check_network: bool = False) -> SystemReport:
        self.system_report = probe_system(
            Path(self.ctx.config.data_dir), Path(self.ctx.config.tools_dir), check_network=check_network
        )
        return self.system_report


class WelcomePage(QWizardPage):
    def __init__(self, ctx: ApplicationContext) -> None:
        super().__init__()
        self.setTitle("1. Welcome to Bacterial Genome Explorer")
        self.setSubTitle("Cross-platform Bioinformatics Desktop Suite")
        layout = QVBoxLayout(self)
        intro = QLabel(
            "This wizard configures Bacterial Genome Explorer automatically with zero manual Python/PATH setup.\n\n"
            "• Detects OS, CPU architecture, RAM, disk space, permissions, and existing tools.\n"
            "• Installs official NCBI Datasets CLI, BLAST+, and HMMER into an isolated user tools directory.\n"
            "• Seamlessly falls back to NCBI Datasets v2 REST API / E-utilities whenever CLI tools are unavailable."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        layout.addStretch()


class OSDetectionPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("2. Operating System Detection")
        self.form = QFormLayout(self)
        self.lbl_os, self.lbl_ver, self.lbl_arch, self.lbl_target, self.lbl_py = (QLabel("-") for _ in range(5))
        self.form.addRow("Operating System:", self.lbl_os)
        self.form.addRow("OS Version:", self.lbl_ver)
        self.form.addRow("CPU Architecture:", self.lbl_arch)
        self.form.addRow("Binary Target Profile:", self.lbl_target)
        self.form.addRow("Embedded Python Runtime:", self.lbl_py)

    def initializePage(self) -> None:
        r = self.wiz.refresh_probe(check_network=False)
        self.lbl_os.setText(f"{r.os_name} {r.os_release}")
        self.lbl_ver.setText(r.os_version)
        self.lbl_arch.setText(r.architecture)
        self.lbl_target.setText(f"{r.normalized_platform} / {r.normalized_arch}")
        self.lbl_py.setText(r.python_version)


class RequirementsPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("3. System Requirements & Existing Tools")
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Check", "Detected Value", "Status"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)

    def initializePage(self) -> None:
        r = self.wiz.system_report or self.wiz.refresh_probe(check_network=False)
        rows = [
            ("Total RAM", f"{r.total_ram_gb:.2f} GB", "OK" if r.total_ram_gb >= 2.0 else "LOW"),
            ("Free Disk Space", f"{r.free_disk_gb:.2f} GB", "OK" if r.free_disk_gb >= 1.0 else "INSUFFICIENT"),
            ("Storage Writable", str(self.wiz.ctx.config.data_dir), "OK" if r.storage_writable else "DENIED"),
            ("NCBI Datasets CLI", r.detected_tools.get("ncbi_datasets") or "Not found", "Detected" if r.detected_tools.get("ncbi_datasets") else "Install / API Fallback"),
            ("BLAST+ (blastp)", r.detected_tools.get("blastp") or "Not found", "Detected" if r.detected_tools.get("blastp") else "Optional"),
            ("HMMER (hmmsearch)", r.detected_tools.get("hmmsearch") or "Not found", "Detected" if r.detected_tools.get("hmmsearch") else "Optional"),
        ]
        self.table.setRowCount(len(rows))
        for i, (k, v, s) in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(k))
            self.table.setItem(i, 1, QTableWidgetItem(v))
            self.table.setItem(i, 2, QTableWidgetItem(s))


class StorageLocationPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("4. Storage Location")
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.path_edit = QLineEdit(self.wiz.ctx.config.data_dir)
        btn = QPushButton("Browse...")
        btn.clicked.connect(self._browse)
        row.addWidget(self.path_edit)
        row.addWidget(btn)
        layout.addLayout(row)
        layout.addStretch()

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Storage Directory", self.path_edit.text())
        if chosen:
            self.path_edit.setText(chosen)

    def validatePage(self) -> bool:
        base = Path(self.path_edit.text().strip())
        try:
            base.mkdir(parents=True, exist_ok=True)
            cfg = self.wiz.ctx.config
            cfg.data_dir, cfg.downloads_dir, cfg.tools_dir = str(base), str(base / "downloads"), str(base / "tools")
            cfg.db_path, cfg.backup_dir, cfg.logs_dir, cfg.reports_dir = (
                str(base / "bge.sqlite3"), str(base / "backups"), str(base / "logs"), str(base / "reports")
            )
            cfg.ensure_directories()
            self.wiz.ctx.config_manager.save(cfg)
            return True
        except Exception as exc:
            QMessageBox.critical(self, "Storage Error", str(exc))
            return False


class ComponentSelectionPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("5. Component Selection")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Required (Bundled): App Runtime, NCBI API Connector, Biopython/FASTA Parser, SQLite"))
        self.chk_datasets = QCheckBox("Install NCBI Datasets CLI (Official NCBI Binary)")
        self.chk_datasets.setChecked(True)
        self.chk_blast = QCheckBox("Install NCBI BLAST+ (Optional Level B local BLASTp)")
        self.chk_hmmer = QCheckBox("Install HMMER (Optional Level C HMM domain search on POSIX)")
        for w in (self.chk_datasets, self.chk_blast, self.chk_hmmer):
            layout.addWidget(w)
        layout.addStretch()


class NCBIToolsInstallPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("6. NCBI Tools Installation")
        layout = QVBoxLayout(self)
        self.status_lbl = QLabel("Click 'Install NCBI Datasets CLI' or continue with built-in NCBI API fallback.")
        self.progress = QProgressBar()
        self.btn_install = QPushButton("Install NCBI Datasets CLI")
        self.btn_install.clicked.connect(self._start)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        for w in (self.status_lbl, self.progress, self.btn_install, self.log):
            layout.addWidget(w)

    def _start(self) -> None:
        if not self.wiz.page_comp.chk_datasets.isChecked():
            self.log.append("Skipped. NCBI API fallback remains enabled.")
            return
        self.btn_install.setEnabled(False)
        run_in_qthread(
            self,
            lambda emit: self.wiz.ctx.component_manager.install_component(
                "ncbi_datasets", on_progress=lambda dp: emit(dp.percent, f"{dp.downloaded_bytes // 1024} KB")
            ),
            on_finished=lambda rec: (self.progress.setValue(100), self.log.append(f"Installed: {rec.install_path}"), self.btn_install.setEnabled(True)),
            on_error=lambda err: (self.log.append(f"Failed (API fallback active): {err}"), self.btn_install.setEnabled(True)),
            on_progress=lambda pct, msg: (self.progress.setValue(int(pct)), self.status_lbl.setText(msg)),
        )


class OptionalToolsInstallPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("7. Optional Bioinformatics Tools Installation")
        layout = QVBoxLayout(self)
        self.status_lbl = QLabel("Install selected optional tools or manage them later in Tools.")
        self.progress = QProgressBar()
        self.btn_install = QPushButton("Install Selected Optional Tools")
        self.btn_install.clicked.connect(self._start)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        for w in (self.status_lbl, self.progress, self.btn_install, self.log):
            layout.addWidget(w)

    def _start(self) -> None:
        targets = [n for n, chk in [("blast_plus", self.wiz.page_comp.chk_blast), ("hmmer", self.wiz.page_comp.chk_hmmer)] if chk.isChecked()]
        if not targets:
            self.log.append("No optional tools selected.")
            return
        self.btn_install.setEnabled(False)

        def work(emit):
            out = []
            for i, name in enumerate(targets):
                emit((i / len(targets)) * 100.0, f"Installing {name}...")
                try:
                    r = self.wiz.ctx.component_manager.install_component(name)
                    out.append(f"{name}: {r.status.value}")
                except Exception as exc:
                    out.append(f"{name}: FAILED ({exc})")
            emit(100.0, "Done")
            return out

        run_in_qthread(
            self, work,
            on_finished=lambda res: (self.log.append("\n".join(res)), self.progress.setValue(100), self.btn_install.setEnabled(True)),
            on_error=lambda e: (self.log.append(e), self.btn_install.setEnabled(True)),
            on_progress=lambda pct, msg: (self.progress.setValue(int(pct)), self.status_lbl.setText(msg)),
        )


class NetworkTestPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("8. Network Test")
        layout = QVBoxLayout(self)
        self.lbl = QLabel("Verify HTTPS access to api.ncbi.nlm.nih.gov.")
        self.btn = QPushButton("Run Network Test")
        self.btn.clicked.connect(self._run)
        layout.addWidget(self.lbl)
        layout.addWidget(self.btn)
        layout.addStretch()

    def _run(self) -> None:
        self.btn.setEnabled(False)
        run_in_qthread(
            self, lambda _p: self.wiz.refresh_probe(check_network=True),
            on_finished=lambda r: (self.btn.setEnabled(True), self.lbl.setText("NCBI Reachable" if r.ncbi_reachable else "Offline Mode")),
            on_error=lambda e: (self.btn.setEnabled(True), self.lbl.setText(e)),
        )


class VerificationPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("9. Installation Verification")
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Component", "Version", "Status", "Install Path"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)

    def initializePage(self) -> None:
        records = self.wiz.ctx.component_manager.refresh_inventory()
        self.table.setRowCount(len(records))
        for i, rec in enumerate(records):
            self.table.setItem(i, 0, QTableWidgetItem(rec.name))
            self.table.setItem(i, 1, QTableWidgetItem(rec.version))
            self.table.setItem(i, 2, QTableWidgetItem(rec.status.value))
            self.table.setItem(i, 3, QTableWidgetItem(rec.install_path or "-"))


class CompletionPage(QWizardPage):
    def __init__(self, wizard: SetupWizard) -> None:
        super().__init__()
        self.wiz = wizard
        self.setTitle("10. Completion")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Setup is complete. Click Finish to launch Bacterial Genome Explorer."))
        layout.addStretch()
