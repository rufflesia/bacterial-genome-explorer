from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QMainWindow, QStackedWidget, QStatusBar, QVBoxLayout, QWidget
from app.bootstrap import load_stylesheet
from app.core.application import ApplicationContext
from app.core.config import APP_DISPLAY_NAME, APP_VERSION
from app.ui.about_page import AboutPage
from app.ui.dashboard import DashboardPage
from app.ui.dialogs.resume_dialog import ResumeSessionDialog
from app.ui.downloads_page import DownloadsPage
from app.ui.explorer_page import ExplorerPage
from app.ui.project_page import ProjectPage
from app.ui.results_page import ResultsPage
from app.ui.settings_page import SettingsPage
from app.ui.tools_page import ToolsPage


class MainWindow(QMainWindow):
    def __init__(self, ctx: ApplicationContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"{APP_DISPLAY_NAME} {APP_VERSION}")
        self.resize(1340, 840)

        central = QWidget()
        self.setCentralWidget(central)
        rl = QHBoxLayout(central)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        sb = QWidget()
        sb.setObjectName("Sidebar")
        sb.setFixedWidth(215)
        sbl = QVBoxLayout(sb)
        brand = QLabel("Bacterial Genome\nExplorer")
        brand.setStyleSheet("font-size: 16px; font-weight: 700; padding: 14px 10px; color: #60A5FA;")
        sbl.addWidget(brand)
        self.nav = QListWidget()
        self.nav.setObjectName("NavList")
        self.nav.addItems([
            "Explorer",
            "Dashboard",
            "Projects",
            "Results & Reports",
            "Downloads",
            "Tools",
            "Settings",
            "About",
        ])
        sbl.addWidget(self.nav)
        rl.addWidget(sb)

        self.stack = QStackedWidget()
        self.explorer_page = ExplorerPage(ctx)
        self.dashboard_page = DashboardPage(ctx)
        self.project_page = ProjectPage(ctx)
        self.results_page = ResultsPage(ctx)
        self.downloads_page = DownloadsPage(ctx)
        self.tools_page = ToolsPage(ctx)
        self.settings_page = SettingsPage(ctx)
        self.about_page = AboutPage()

        self.pages = [
            self.explorer_page,
            self.dashboard_page,
            self.project_page,
            self.results_page,
            self.downloads_page,
            self.tools_page,
            self.settings_page,
            self.about_page,
        ]
        for p in self.pages:
            self.stack.addWidget(p)
        rl.addWidget(self.stack, 1)

        self.nav.currentRowChanged.connect(self._on_page)
        self.explorer_page.workspace_updated.connect(self._refresh_all)
        self.project_page.project_changed.connect(self._refresh_all)
        self.downloads_page.downloads_updated.connect(self._refresh_all, Qt.ConnectionType.QueuedConnection)
        self.settings_page.settings_saved.connect(self._apply_theme)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready")
        self.nav.setCurrentRow(0)
        QTimer.singleShot(300, self._check_resume)

    def _on_page(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        if hasattr(self.pages[idx], "refresh"):
            self.pages[idx].refresh()

    def _refresh_all(self) -> None:
        for p in self.pages:
            if hasattr(p, "refresh"):
                p.refresh()

    def _apply_theme(self) -> None:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            app.setStyleSheet(load_stylesheet(self.ctx.config.theme))

    def _check_resume(self) -> None:
        summary = self.ctx.repo.get_recovery_summary(self.ctx.project_service.active_project_id)
        if summary["has_resumable_work"]:
            dlg = ResumeSessionDialog(summary, self)
            if dlg.exec() and dlg.selected_action in (dlg.ACTION_RESUME, dlg.ACTION_RESTART):
                self.nav.setCurrentRow(4 if (summary["incomplete_downloads"] or summary["failed_downloads"]) else 0)
