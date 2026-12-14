from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
from app.core.config import APP_DISPLAY_NAME, APP_VERSION


class AboutPage(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        t = QLabel(f"{APP_DISPLAY_NAME} v{APP_VERSION}")
        t.setStyleSheet("font-size: 22px; font-weight: 700;")
        layout.addWidget(t)
        info = QLabel(
            "Cross-platform Bioinformatics Desktop Application.\n"
            "Official sources: NCBI Datasets, NCBI E-utilities, NCBI BLAST+, EddyLab HMMER.\n"
            "License: MIT"
        )
        info.setWordWrap(True)
        layout.addWidget(info)
        layout.addStretch()
