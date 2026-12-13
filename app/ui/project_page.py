from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext


class ProjectPage(QWidget):
    project_changed = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        title = QLabel("Projects")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Project Name")
        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText("Description")
        btn_create = QPushButton("Create")
        btn_create.clicked.connect(self._create)
        row.addWidget(self.name_edit, 2)
        row.addWidget(self.desc_edit, 3)
        row.addWidget(btn_create)
        layout.addLayout(row)

        act = QHBoxLayout()
        for label, cb in [("Open Selected", self._open), ("Close Active", self._close), ("Backup DB", self._backup), ("Export ZIP", self._export)]:
            b = QPushButton(label)
            b.clicked.connect(cb)
            act.addWidget(b)
        act.addStretch()
        layout.addLayout(act)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["ID", "Name", "Description", "Created At"])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.refresh()

    def refresh(self) -> None:
        projs = self.ctx.project_service.list_projects()
        self.table.setRowCount(len(projs))
        for i, p in enumerate(projs):
            for j, v in enumerate([str(p.id), p.name, p.description, p.created_at]):
                self.table.setItem(i, j, QTableWidgetItem(v))

    def _selected_id(self):
        r = self.table.currentRow()
        return int(self.table.item(r, 0).text()) if r >= 0 else None

    def _create(self) -> None:
        if not self.name_edit.text().strip():
            return
        self.ctx.project_service.create_project(self.name_edit.text(), self.desc_edit.text())
        self.name_edit.clear()
        self.desc_edit.clear()
        self.refresh()
        self.project_changed.emit()

    def _open(self) -> None:
        pid = self._selected_id()
        if pid is not None:
            self.ctx.project_service.open_project(pid)
            self.project_changed.emit()

    def _close(self) -> None:
        self.ctx.project_service.close_project()
        self.project_changed.emit()

    def _backup(self) -> None:
        dest = self.ctx.project_service.backup_database()
        QMessageBox.information(self, "Backup", f"Saved to {dest}")

    def _export(self) -> None:
        pid = self._selected_id() or self.ctx.project_service.active_project_id
        if pid is None:
            return
        out, _ = QFileDialog.getSaveFileName(self, "Export Project", f"project_{pid}.zip", "ZIP (*.zip)")
        if out:
            self.ctx.project_service.export_project_archive(pid, Path(out))
            QMessageBox.information(self, "Exported", f"Saved to {out}")
