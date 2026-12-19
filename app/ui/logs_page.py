from __future__ import annotations

from typing import List

from app.ui.theme_helpers import theme_color
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.domain.models.entities import LogEntry
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager


class LogsPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._logs: List[LogEntry] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        hdr = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        t = QLabel("Activity & Error Logs")
        t.setProperty("class", "PageTitle")
        sub = QLabel(f"Logs auto-prune to the latest {ctx.config.log_max_entries:,} entries (file rotation 5 MB × 5). Click any error for diagnosis.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(t)
        t_col.addWidget(sub)
        hdr.addLayout(t_col, 1)

        self.level_combo = QComboBox()
        self.level_combo.addItems(["ALL", "ERROR", "WARNING", "INFO"])
        self.level_combo.currentTextChanged.connect(self.refresh)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search logs...")
        self.search_edit.setMaximumWidth(200)
        self.search_edit.textChanged.connect(self._filter_rows)

        btn_open_dir = QPushButton("Open Log Folder")
        btn_open_dir.setProperty("class", "SecondaryBtn")
        btn_open_dir.clicked.connect(lambda: reveal_in_file_manager(self.ctx.config.logs_dir))

        btn_clear = QPushButton("Clear Logs")
        btn_clear.setProperty("class", "DangerBtn")
        btn_clear.clicked.connect(self._clear_logs)

        for w in (self.level_combo, self.search_edit, btn_open_dir, btn_clear):
            hdr.addWidget(w)
        root.addLayout(hdr)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Timestamp", "Level", "Category", "Message"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.currentCellChanged.connect(self._on_row_selected)
        root.addWidget(self.table, 1)

        # Diagnosis & Remediation Card
        diag = QFrame()
        diag.setProperty("class", "InfoBanner")
        dl = QVBoxLayout(diag)
        dl.setSpacing(4)
        self.lbl_exp = QLabel("Explanation: Select a log entry above to inspect diagnostic notes.")
        self.lbl_exp.setWordWrap(True)
        self.lbl_exp.setStyleSheet("font-weight: 600;")
        self.lbl_fix = QLabel("Suggested Action: -")
        self.lbl_fix.setWordWrap(True)
        self.lbl_fix.setProperty("class", "MutedText")
        dl.addWidget(self.lbl_exp)
        dl.addWidget(self.lbl_fix)
        root.addWidget(diag)

        self.refresh()

    def refresh(self) -> None:
        pid = self.ctx.project_service.active_project_id
        lvl = self.level_combo.currentText()
        self._logs = self.ctx.repo.list_app_logs(project_id=pid, level=lvl, limit=500)
        self.table.setRowCount(len(self._logs))
        for i, entry in enumerate(self._logs):
            self.table.setItem(i, 0, QTableWidgetItem((entry.created_at or "")[:19].replace("T", " ")))
            lv_item = QTableWidgetItem(entry.level)
            if entry.level == "ERROR":
                lv_item.setForeground(theme_color(self.ctx.config.theme, "danger"))
            elif entry.level == "WARNING":
                lv_item.setForeground(theme_color(self.ctx.config.theme, "warning"))
            else:
                lv_item.setForeground(theme_color(self.ctx.config.theme, "success"))
            self.table.setItem(i, 1, lv_item)
            self.table.setItem(i, 2, QTableWidgetItem(entry.category))
            self.table.setItem(i, 3, QTableWidgetItem(entry.message))
        self._filter_rows()

    def _filter_rows(self) -> None:
        q = self.search_edit.text().strip().lower()
        for r in range(self.table.rowCount()):
            txt = " ".join(
                (self.table.item(r, c).text() if self.table.item(r, c) else "") for c in range(4)
            ).lower()
            self.table.setRowHidden(r, bool(q) and q not in txt)

    def _on_row_selected(self, row: int, *_args) -> None:
        if 0 <= row < len(self._logs):
            e = self._logs[row]
            self.lbl_exp.setText(f"Explanation: {e.explanation or 'Routine status event.'}")
            self.lbl_fix.setText(f"Suggested Action: {e.suggestion or 'No action required.'}")

    def _clear_logs(self) -> None:
        if QMessageBox.question(self, "Clear Logs", "Clear all logged entries for this project?") == QMessageBox.Yes:
            self.ctx.repo.clear_app_logs(self.ctx.project_service.active_project_id)
            self.refresh()
