from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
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
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.ui.about_page import AboutPage
from app.ui.dashboard import DashboardPage
from app.ui.dialogs.resume_dialog import ResumeSessionDialog
from app.ui.downloads_page import DownloadsPage
from app.ui.explorer_page import ExplorerPage
from app.ui.icon_factory import make_nav_icon
from app.ui.project_page import ProjectPage
from app.ui.results_page import ResultsPage
from app.ui.settings_page import SettingsPage
from app.ui.tools_page import ToolsPage


NAV_ITEMS = [
    ("Explorer", "explorer"),
    ("Dashboard", "dashboard"),
    ("Projects", "projects"),
    ("Results & Reports", "results"),
    ("Downloads", "downloads"),
    ("Tools", "tools"),
    ("Settings", "settings"),
    ("About", "about"),
]


class MainWindow(QMainWindow):
    def __init__(self, ctx: ApplicationContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"{APP_DISPLAY_NAME} {APP_VERSION}")
        self.setMinimumSize(920, 580)
        self.resize(1120, 690)

        central = QWidget()
        self.setCentralWidget(central)
        rl = QHBoxLayout(central)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        # ---- Polished Modern Left Sidebar ----
        sb = QWidget()
        sb.setObjectName("Sidebar")
        sb.setFixedWidth(196)
        sbl = QVBoxLayout(sb)
        sbl.setContentsMargins(10, 12, 10, 12)
        sbl.setSpacing(8)

        brand_card = QFrame()
        brand_card.setObjectName("SidebarBrandCard")
        bc_lay = QHBoxLayout(brand_card)
        bc_lay.setContentsMargins(4, 2, 4, 12)
        bc_lay.setSpacing(9)

        icon_lbl = QLabel()
        icon_file = Path(__file__).parent.parent / "resources" / "icons" / "app_icon.png"
        if icon_file.exists():
            pm = QPixmap(str(icon_file)).scaled(30, 30, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon_lbl.setPixmap(pm)
            bc_lay.addWidget(icon_lbl)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        brand_name = QLabel("Genome Explorer")
        brand_name.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC;")
        ver_row = QHBoxLayout()
        ver_row.setContentsMargins(0, 0, 0, 0)
        ver_pill = QLabel(f"v{APP_VERSION}")
        ver_pill.setObjectName("VersionPill")
        ver_row.addWidget(ver_pill)
        ver_row.addStretch()
        title_box.addWidget(brand_name)
        title_box.addLayout(ver_row)
        bc_lay.addLayout(title_box, 1)
        sbl.addWidget(brand_card)

        sec_lbl = QLabel("WORKSPACE")
        sec_lbl.setProperty("class", "SidebarSection")
        sbl.addWidget(sec_lbl)

        self.nav = QListWidget()
        self.nav.setObjectName("NavList")
        self.nav.setIconSize(QSize(16, 16))
        self.nav.setSpacing(1)
        for label, icon_key in NAV_ITEMS:
            item = QListWidgetItem(make_nav_icon(icon_key, "#94A3B8", 18), label)
            item.setData(Qt.UserRole, icon_key)
            self.nav.addItem(item)
        sbl.addWidget(self.nav, 1)

        # Bottom Active Project Compact Card
        proj_card = QFrame()
        proj_card.setObjectName("SidebarProjectCard")
        pc_lay = QVBoxLayout(proj_card)
        pc_lay.setContentsMargins(6, 4, 6, 4)
        pc_lay.setSpacing(4)
        pc_hdr = QLabel("ACTIVE PROJECT")
        pc_hdr.setStyleSheet("font-size: 9.5px; font-weight: 700; color: #64748B; letter-spacing: 0.6px;")
        self.sb_project_lbl = QLabel("Default Project")
        self.sb_project_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600; color: #E2E8F0;")
        self.sb_project_lbl.setWordWrap(True)
        btn_open_ws = QPushButton("Open Data Folder")
        btn_open_ws.setProperty("class", "SecondaryBtn")
        btn_open_ws.setStyleSheet("padding: 3px 8px; font-size: 11px;")
        btn_open_ws.clicked.connect(lambda: reveal_in_file_manager(self.ctx.config.data_dir))
        pc_lay.addWidget(pc_hdr)
        pc_lay.addWidget(self.sb_project_lbl)
        pc_lay.addWidget(btn_open_ws)
        sbl.addWidget(proj_card)

        rl.addWidget(sb)

        # ---- Main Content Stack ----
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
        self.results_page.results_updated.connect(self._refresh_all)
        self.downloads_page.downloads_updated.connect(self._refresh_all, Qt.ConnectionType.QueuedConnection)
        self.settings_page.settings_saved.connect(self._apply_theme)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready")
        self.nav.setCurrentRow(0)
        self._update_sidebar_project_badge()
        QTimer.singleShot(300, self._check_resume)

    def _update_nav_icons(self, active_idx: int) -> None:
        is_light = self.ctx.config.theme == "light"
        active_col = "#2563EB" if is_light else "#60A5FA"
        idle_col = "#64748B" if is_light else "#94A3B8"
        for i in range(self.nav.count()):
            it = self.nav.item(i)
            key = it.data(Qt.UserRole) or "about"
            it.setIcon(make_nav_icon(key, active_col if i == active_idx else idle_col, 18))

    def _update_sidebar_project_badge(self) -> None:
        proj = self.ctx.project_service.get_active_project()
        self.sb_project_lbl.setText(proj.name if proj else "No Active Project")

    def _on_page(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self._update_nav_icons(idx)
        if hasattr(self.pages[idx], "refresh"):
            self.pages[idx].refresh()

    def _refresh_all(self) -> None:
        self._update_sidebar_project_badge()
        for p in self.pages:
            if hasattr(p, "refresh"):
                p.refresh()

    def _apply_theme(self) -> None:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            app.setStyleSheet(load_stylesheet(self.ctx.config.theme))
        self._update_nav_icons(self.nav.currentRow())

    def _check_resume(self) -> None:
        summary = self.ctx.repo.get_recovery_summary(self.ctx.project_service.active_project_id)
        if summary["has_resumable_work"]:
            dlg = ResumeSessionDialog(summary, self)
            if dlg.exec() and dlg.selected_action in (dlg.ACTION_RESUME, dlg.ACTION_RESTART):
                self.nav.setCurrentRow(4 if (summary["incomplete_downloads"] or summary["failed_downloads"]) else 0)
