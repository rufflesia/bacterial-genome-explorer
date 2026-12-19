from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget
from app.core.config import APP_DISPLAY_NAME, APP_VERSION


class AboutPage(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        t = QLabel(f"{APP_DISPLAY_NAME} v{APP_VERSION}")
        t.setProperty("class", "PageTitle")
        layout.addWidget(t)

        card = QFrame()
        card.setProperty("class", "Card")
        c_lay = QVBoxLayout(card)
        c_lay.setSpacing(6)
        info = QLabel(
            "Cross-platform Bioinformatics Desktop Application for bacterial genome retrieval, "
            "WP_ protein & coding DNA extraction, multi-level protein family analysis, and Excel/CSV reporting.\n\n"
            "Official Upstream Sources:\n"
            "• NCBI Datasets v2 CLI & REST API\n"
            "• NCBI E-utilities & Identical Protein Groups (IPG)\n"
            "• NCBI BLAST+ & EddyLab HMMER\n\n"
            "License: MIT (see THIRD_PARTY_NOTICES.md for Qt/PySide6 LGPLv3 notice)"
        )
        info.setWordWrap(True)
        c_lay.addWidget(info)
        layout.addWidget(card)
        layout.addStretch()
