from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.domain.models.entities import ComponentStatus
from app.ui.qt_worker import run_in_qthread


class ToolsPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        t = QLabel("Component & Tool Manager")
        t.setProperty("class", "PageTitle")
        top.addWidget(t)
        top.addStretch()

        self.btn_install = QPushButton("Install / Update Selected")
        self.btn_rollback = QPushButton("Rollback Selected")
        self.btn_rollback.setProperty("class", "SecondaryBtn")
        self.btn_verify = QPushButton("Verify All")
        self.btn_verify.setProperty("class", "SecondaryBtn")
        self.btn_wizard = QPushButton("Re-run Setup Wizard")
        self.btn_wizard.setProperty("class", "SecondaryBtn")

        self.btn_install.clicked.connect(self._install)
        self.btn_rollback.clicked.connect(self._rollback)
        self.btn_verify.clicked.connect(lambda: self.refresh(verify_exec=True))
        self.btn_wizard.clicked.connect(self._open_wizard)

        for b in (self.btn_install, self.btn_rollback, self.btn_verify, self.btn_wizard):
            top.addWidget(b)
        layout.addLayout(top)

        self.status_lbl = QLabel("Select an optional tool row and click Install / Update.")
        self.status_lbl.setProperty("class", "MutedText")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        layout.addWidget(self.status_lbl)
        layout.addWidget(self.progress)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Component", "Version", "Status", "Install Path", "SHA256", "Official Source"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        layout.addWidget(self.table, 1)
        self.refresh()

    def refresh(self, verify_exec: bool = False) -> None:
        recs = self.ctx.component_manager.refresh_inventory(verify_exec=verify_exec)
        self.table.setRowCount(len(recs))
        for i, r in enumerate(recs):
            self.table.setItem(i, 0, QTableWidgetItem(r.name))
            self.table.setItem(i, 1, QTableWidgetItem(r.version))
            st = QTableWidgetItem(r.status.value)
            if r.status == ComponentStatus.VERIFIED:
                st.setForeground(QColor("#34D399"))
            elif r.status == ComponentStatus.FAILED:
                st.setForeground(QColor("#F87171"))
            self.table.setItem(i, 2, st)
            self.table.setItem(i, 3, QTableWidgetItem(r.install_path or "-"))
            self.table.setItem(i, 4, QTableWidgetItem((r.sha256 or "")[:16]))
            self.table.setItem(i, 5, QTableWidgetItem(r.download_url or "built-in"))

    def _sel(self):
        r = self.table.currentRow()
        return self.table.item(r, 0).text() if r >= 0 else None

    def _install(self) -> None:
        name = self._sel()
        if not name:
            QMessageBox.information(self, "Select Tool", "Please select a component row first.")
            return
        if not self.ctx.component_manager.is_supported_on_current_platform(name):
            QMessageBox.information(
                self,
                "Platform Notice",
                f"'{name}' does not have an automated native binary for this platform.",
            )
            return

        self.btn_install.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.status_lbl.setText(f"Downloading {name}...")

        def work(emit):
            return self.ctx.component_manager.install_component(
                name,
                on_progress=lambda dp: emit(dp.percent, f"Downloading {name}: {dp.downloaded_bytes // 1024} KB ({dp.percent:.0f}%)"),
            )

        def done(rec):
            self.btn_install.setEnabled(True)
            self.progress.setValue(100)
            self.status_lbl.setText(f"Installed {rec.name} ({rec.status.value})")
            self.refresh()
            QMessageBox.information(self, "Installed", f"{rec.name} is now {rec.status.value}.\nLocation: {rec.install_path}")

        def err(msg):
            self.btn_install.setEnabled(True)
            self.progress.setVisible(False)
            self.status_lbl.setText(f"Failed to install {name}: {msg}")
            self.refresh()
            QMessageBox.critical(self, "Installation Failed", msg)

        run_in_qthread(
            self,
            work,
            done,
            err,
            on_progress=lambda pct, msg: (self.progress.setValue(int(pct)), self.status_lbl.setText(msg)),
        )

    def _rollback(self) -> None:
        name = self._sel()
        if name:
            ok = self.ctx.component_manager.rollback_component(name)
            self.refresh()
            QMessageBox.information(self, "Rollback", "Rolled back successfully." if ok else "No backup available.")

    def _open_wizard(self) -> None:
        from app.ui.setup_wizard import SetupWizard
        wiz = SetupWizard(self.ctx, self)
        wiz.exec()
        self.refresh()
