from __future__ import annotations

from pathlib import Path
from typing import List

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from app.bootstrap import load_stylesheet
from app.core.application import ApplicationContext
from app.core.config import APP_DISPLAY_NAME, APP_VERSION
from app.ui.dialogs.resume_dialog import ResumeSessionDialog
from app.ui.downloads_page import DownloadsPage
from app.ui.files_page import FilesPage
from app.ui.logs_page import LogsPage
from app.ui.project_launcher import ProjectLauncherDialog
from app.ui.project_showcase_page import ProjectShowcasePage
from app.ui.search_page import SearchPage
from app.ui.settings_page import SettingsPage
from app.ui.table_builder_page import TableBuilderPage


TOP_TABS = [
    ("Project", 0),
    ("Search", 1),
    ("Files", 2),
    ("Downloads", 3),
    ("Logs", 4),
    ("Settings", 5),
]


class MainWindow(QMainWindow):
    def __init__(self, ctx: ApplicationContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"{APP_DISPLAY_NAME} {APP_VERSION}")
        self.setMinimumSize(940, 600)
        self.resize(1160, 720)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Top Navigation Bar ----
        topbar = QFrame()
        topbar.setObjectName("TopNavBar")
        tb_lay = QHBoxLayout(topbar)
        tb_lay.setContentsMargins(14, 8, 14, 8)
        tb_lay.setSpacing(6)

        icon_lbl = QLabel()
        icon_file = Path(__file__).parent.parent / "resources" / "icons" / "app_icon.png"
        if icon_file.exists():
            pm = QPixmap(str(icon_file)).scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon_lbl.setPixmap(pm)
            tb_lay.addWidget(icon_lbl)

        self.proj_title_lbl = QLabel("Project")
        self.proj_title_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC; padding-right: 10px;")
        tb_lay.addWidget(self.proj_title_lbl)

        self.nav_buttons: List[QPushButton] = []
        for label, idx in TOP_TABS:
            btn = QPushButton(label)
            btn.setProperty("class", "TopNavBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self.switch_tab(i))
            tb_lay.addWidget(btn)
            self.nav_buttons.append(btn)

        # Dynamic Table Builder button (appears when opened from Files -> Create Table)
        self.btn_table_tab = QPushButton("Table Builder")
        self.btn_table_tab.setProperty("class", "TopNavBtn")
        self.btn_table_tab.setVisible(False)
        self.btn_table_tab.clicked.connect(lambda: self.switch_tab(6))
        tb_lay.addWidget(self.btn_table_tab)
        self.nav_buttons.append(self.btn_table_tab)

        tb_lay.addStretch()

        self.btn_switch_proj = QPushButton("Switch Project")
        self.btn_switch_proj.setProperty("class", "SecondaryBtn")
        self.btn_switch_proj.clicked.connect(self._switch_project)
        tb_lay.addWidget(self.btn_switch_proj)
        root.addWidget(topbar)

        # ---- Pages Stack ----
        self.stack = QStackedWidget()
        self.project_page = ProjectShowcasePage(ctx)
        self.search_page = SearchPage(ctx)
        self.files_page = FilesPage(ctx)
        self.downloads_page = DownloadsPage(ctx)
        self.logs_page = LogsPage(ctx)
        self.settings_page = SettingsPage(ctx)
        self.table_builder_page = TableBuilderPage(ctx)

        self.pages = [
            self.project_page,
            self.search_page,
            self.files_page,
            self.downloads_page,
            self.logs_page,
            self.settings_page,
            self.table_builder_page,
        ]
        for p in self.pages:
            self.stack.addWidget(p)
        root.addWidget(self.stack, 1)

        # Cross-page signals
        self.project_page.project_updated.connect(self._refresh_all)
        self.project_page.open_files_requested.connect(lambda: self.switch_tab(2))
        self.search_page.files_added.connect(self._on_search_files_added)
        self.files_page.files_updated.connect(self._refresh_all)
        self.files_page.add_new_requested.connect(lambda: self.switch_tab(1))
        self.files_page.create_table_requested.connect(self._open_table_builder)
        self.settings_page.settings_saved.connect(self._apply_theme)

        # Keyboard shortcuts (Ctrl+K Search, Ctrl+F Find Protein, Ctrl+E Export)
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self._shortcut_search)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self._shortcut_find_protein)
        QShortcut(QKeySequence("Ctrl+E"), self).activated.connect(self._shortcut_export)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready  ·  Ctrl+K Search  ·  Ctrl+F Find Protein  ·  Ctrl+E Export")
        self._update_project_header()
        self.switch_tab(0)
        QTimer.singleShot(300, self._check_resume)

    def _update_project_header(self) -> None:
        proj = self.ctx.project_service.get_active_project()
        if proj:
            self.proj_title_lbl.setText(proj.name)
            self.setWindowTitle(f"{proj.name} — {APP_DISPLAY_NAME} {APP_VERSION}")

    def switch_tab(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        for i, btn in enumerate(self.nav_buttons):
            btn.setProperty("class", "TopNavBtnActive" if i == idx else "TopNavBtn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        page = self.pages[idx]
        if hasattr(page, "refresh"):
            page.refresh()

    def _on_search_files_added(self) -> None:
        self._refresh_all()
        self.switch_tab(2)  # Jump cleanly to Files so user sees newly added items immediately

    def _open_table_builder(self, assembly_ids: List[int]) -> None:
        self.btn_table_tab.setVisible(True)
        self.table_builder_page.load_selection(assembly_ids)
        self.switch_tab(6)

    def _switch_project(self) -> None:
        dlg = ProjectLauncherDialog(self.ctx, self)
        if dlg.exec() == QDialog.Accepted:
            self._update_project_header()
            self._refresh_all()
            self.switch_tab(0)

    def _refresh_all(self) -> None:
        self._update_project_header()
        for p in self.pages:
            if hasattr(p, "refresh"):
                p.refresh()

    def _apply_theme(self) -> None:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            app.setStyleSheet(load_stylesheet(self.ctx.config.theme))

    def _shortcut_search(self) -> None:
        self.switch_tab(1)
        self.search_page.focus_search_input()

    def _shortcut_find_protein(self) -> None:
        self.switch_tab(2)
        self.files_page.focus_find_protein()

    def _shortcut_export(self) -> None:
        self.switch_tab(0)
        self.project_page.trigger_quick_export()

    def _check_resume(self) -> None:
        summary = self.ctx.repo.get_recovery_summary(self.ctx.project_service.active_project_id)
        if summary["has_resumable_work"]:
            dlg = ResumeSessionDialog(summary, self)
            if dlg.exec() and dlg.selected_action in (dlg.ACTION_RESUME, dlg.ACTION_RESTART):
                self.switch_tab(3 if (summary["incomplete_downloads"] or summary["failed_downloads"]) else 2)
