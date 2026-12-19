from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext


class ProjectPage(QWidget):
    project_changed = Signal()

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        title = QLabel("Projects")
        title.setProperty("class", "PageTitle")
        sub = QLabel("Organize independent genome cohorts, back up SQLite, or export project archives.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(title)
        t_col.addWidget(sub)
        layout.addLayout(t_col)

        create_card = QFrame()
        create_card.setProperty("class", "Card")
        row = QHBoxLayout(create_card)
        row.setContentsMargins(4, 2, 4, 2)
        row.setSpacing(8)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("New project name...")
        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText("Short description (optional)")
        btn_create = QPushButton("Create Project")
        btn_create.clicked.connect(self._create)
        row.addWidget(self.name_edit, 2)
        row.addWidget(self.desc_edit, 3)
        row.addWidget(btn_create)
        layout.addWidget(create_card)

        act = QHBoxLayout()
        act.setSpacing(6)
        btn_open = QPushButton("Open Selected")
        btn_backup = QPushButton("Backup Database")
        btn_backup.setProperty("class", "SecondaryBtn")
        btn_export = QPushButton("Export Project ZIP")
        btn_export.setProperty("class", "SecondaryBtn")
        btn_open.clicked.connect(self._open)
        btn_backup.clicked.connect(self._backup)
        btn_export.clicked.connect(self._export)
        for b in (btn_open, btn_backup, btn_export):
            act.addWidget(b)
        act.addStretch()
        layout.addLayout(act)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["ID", "Name", "Description", "Created At"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._open())
        layout.addWidget(self.table, 1)
        self.refresh()

    def refresh(self) -> None:
        projs = self.ctx.project_service.list_projects()
        active_id = self.ctx.project_service.active_project_id
        self.table.setRowCount(len(projs))
        for i, p in enumerate(projs):
            name_disp = f"{p.name} (Active)" if p.id == active_id else p.name
            for j, v in enumerate([str(p.id), name_disp, p.description, p.created_at[:19].replace("T", " ")]):
                self.table.setItem(i, j, QTableWidgetItem(v))

    def _selected_id(self):
        r = self.table.currentRow()
        return int(self.table.item(r, 0).text()) if r >= 0 else None

    def _create(self) -> None:
        if not self.name_edit.text().strip():
            return
        try:
            self.ctx.project_service.create_project(self.name_edit.text(), self.desc_edit.text())
            self.name_edit.clear()
            self.desc_edit.clear()
            self.refresh()
            self.project_changed.emit()
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))

    def _open(self) -> None:
        pid = self._selected_id()
        if pid is not None:
            self.ctx.project_service.open_project(pid)
            self.refresh()
            self.project_changed.emit()

    def _backup(self) -> None:
        dest = self.ctx.project_service.backup_database()
        QMessageBox.information(self, "Backup Created", f"Database backed up to:\n{dest}")

    def _export(self) -> None:
        pid = self._selected_id() or self.ctx.project_service.active_project_id
        if pid is None:
            return
        out, _ = QFileDialog.getSaveFileName(self, "Export Project", f"project_{pid}.zip", "ZIP (*.zip)")
        if out:
            self.ctx.project_service.export_project_archive(pid, Path(out))
            QMessageBox.information(self, "Exported", f"Project archive saved to:\n{out}")
