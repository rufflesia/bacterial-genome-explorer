from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
from app.core.application import ApplicationContext
from app.ui.qt_worker import run_in_qthread


class ToolsPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        t = QLabel("Component Manager"); t.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(t); top.addStretch()
        for lbl, cb in [("Install / Update", self._install), ("Rollback", self._rollback), ("Verify All", self.refresh)]:
            b = QPushButton(lbl); b.clicked.connect(cb); top.addWidget(b)
        layout.addLayout(top)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Component", "Version", "Platform", "Status", "Path", "SHA256", "Source URL"])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.refresh()

    def refresh(self) -> None:
        recs = self.ctx.component_manager.refresh_inventory()
        self.table.setRowCount(len(recs))
        for i, r in enumerate(recs):
            for j, v in enumerate([r.name, r.version, f"{r.platform}/{r.architecture}", r.status.value, r.install_path or "-", (r.sha256 or "")[:16], r.download_url or "built-in"]):
                self.table.setItem(i, j, QTableWidgetItem(v))

    def _sel(self):
        r = self.table.currentRow()
        return self.table.item(r, 0).text() if r >= 0 else None

    def _install(self) -> None:
        name = self._sel()
        if not name: return
        run_in_qthread(self, lambda _p: self.ctx.component_manager.install_component(name),
                       lambda r: (self.refresh(), QMessageBox.information(self, "Installed", f"{r.name}: {r.status.value}")),
                       lambda e: (self.refresh(), QMessageBox.critical(self, "Failed", e)))

    def _rollback(self) -> None:
        name = self._sel()
        if name:
            ok = self.ctx.component_manager.rollback_component(name)
            self.refresh()
            QMessageBox.information(self, "Rollback", "Rolled back." if ok else "No backup available.")
