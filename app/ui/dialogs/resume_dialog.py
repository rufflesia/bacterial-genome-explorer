from __future__ import annotations

from typing import Dict
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class ResumeSessionDialog(QDialog):
    ACTION_IGNORE = 0
    ACTION_RESUME = 1
    ACTION_RESTART = 2

    def __init__(self, summary: Dict[str, int], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Resume Previous Session")
        self.selected_action = self.ACTION_IGNORE
        layout = QVBoxLayout(self)
        msg = QLabel(
            f"Incomplete downloads: {summary.get('incomplete_downloads', 0)}\n"
            f"Failed downloads: {summary.get('failed_downloads', 0)}\n"
            f"Pending analyses: {summary.get('pending_analyses', 0)}\n"
            f"Completed assemblies: {summary.get('completed_assemblies', 0)}"
        )
        layout.addWidget(msg)
        row = QHBoxLayout()
        for text, act in [("Resume Pending", self.ACTION_RESUME), ("Retry Failed", self.ACTION_RESTART), ("Later", self.ACTION_IGNORE)]:
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, a=act: self._pick(a))
            row.addWidget(b)
        layout.addLayout(row)

    def _pick(self, action: int) -> None:
        self.selected_action = action
        self.accept()
