from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QMainWindow, QStackedWidget, QStatusBar, QVBoxLayout, QWidget
from app.bootstrap import load_stylesheet
from app.core.application import ApplicationContext
from app.core.config import APP_DISPLAY_NAME, APP_VERSION
from app.ui.about_page import AboutPage
from app.ui.analysis_page import AnalysisPage
from app.ui.assemblies_page import AssembliesPage
from app.ui.dashboard import DashboardPage
from app.ui.dialogs.resume_dialog import ResumeSessionDialog
from app.ui.downloads_page import DownloadsPage
from app.ui.organism_page import OrganismPage
from app.ui.project_page import ProjectPage
from app.ui.protein_page import ProteinPage
from app.ui.reports_page import ReportsPage
from app.ui.results_page import ResultsPage
from app.ui.settings_page import SettingsPage
from app.ui.tools_page import ToolsPage


class MainWindow(QMainWindow):
    def __init__(self, ctx: ApplicationContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"{APP_DISPLAY_NAME} {APP_VERSION}")
        self.resize(1320, 820)

        central = QWidget()
        self.setCentralWidget(central)
        rl = QHBoxLayout(central)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        sb = QWidget()
        sb.setObjectName("Sidebar")
        sb.setFixedWidth(220)
        sbl = QVBoxLayout(sb)
        brand = QLabel("Bacterial Genome\nExplorer")
        brand.setStyleSheet("font-size: 16px; font-weight: 700; padding: 14px 10px; color: #60A5FA;")
        sbl.addWidget(brand)
        self.nav = QListWidget()
        self.nav.setObjectName("NavList")
        self.nav.addItems(["Dashboard", "Projects", "Organisms", "Assemblies", "Protein Search", "Analysis", "Downloads", "Results", "Reports", "Tools", "Settings", "About"])
        sbl.addWidget(self.nav)
        rl.addWidget(sb)

        self.stack = QStackedWidget()
        self.pages = [
            DashboardPage(ctx), ProjectPage(ctx), OrganismPage(ctx), AssembliesPage(ctx),
            ProteinPage(ctx), AnalysisPage(ctx), DownloadsPage(ctx), ResultsPage(ctx),
            ReportsPage(ctx), ToolsPage(ctx), SettingsPage(ctx), AboutPage(),
        ]
        for p in self.pages:
            self.stack.addWidget(p)
        rl.addWidget(self.stack, 1)

        self.nav.currentRowChanged.connect(self._on_page)
        self.pages[1].project_changed.connect(self._refresh_all)
        self.pages[2].data_updated.connect(self._refresh_all)
        self.pages[5].analysis_finished.connect(self._refresh_all)
        self.pages[6].downloads_updated.connect(self._refresh_all, Qt.ConnectionType.QueuedConnection)
        self.pages[10].settings_saved.connect(self._apply_theme)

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
                self.nav.setCurrentRow(6 if (summary["incomplete_downloads"] or summary["failed_downloads"]) else 5)
