from __future__ import annotations

import sys
from pathlib import Path
from app.core.application import ApplicationContext
from app.core.config import APP_DISPLAY_NAME, APP_VERSION


def load_stylesheet(theme: str) -> str:
    res_base = Path(__file__).parent / "resources"
    qss_file = res_base / "styles" / ("dark.qss" if theme == "dark" else "light.qss")
    if not qss_file.exists():
        return ""
    text = qss_file.read_text(encoding="utf-8")
    chk_icon = (res_base / "icons" / "check_white.png").resolve().as_posix()
    return text.replace("{{CHECK_ICON}}", chk_icon)


def get_app_icon_path() -> Path | None:
    icon = Path(__file__).parent / "resources" / "icons" / "app_icon.png"
    return icon if icon.exists() else None


def run_desktop_app() -> int:
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QDialog
    from app.ui.main_window import MainWindow
    from app.ui.project_launcher import ProjectLauncherDialog
    from app.ui.setup_wizard import SetupWizard

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(APP_DISPLAY_NAME)
    qt_app.setApplicationVersion(APP_VERSION)
    icon_path = get_app_icon_path()
    if icon_path:
        qt_app.setWindowIcon(QIcon(str(icon_path)))

    ctx = ApplicationContext()
    qt_app.setStyleSheet(load_stylesheet(ctx.config.theme))

    if not ctx.config.setup_completed:
        wizard = SetupWizard(ctx)
        if wizard.exec() != QDialog.Accepted:
            ctx.shutdown()
            return 0
        ctx.config.setup_completed = True
        ctx.config_manager.save(ctx.config)

    launcher = ProjectLauncherDialog(ctx)
    if launcher.exec() != QDialog.Accepted:
        ctx.shutdown()
        return 0

    window = MainWindow(ctx)
    window.show()
    exit_code = qt_app.exec()
    ctx.shutdown()
    return exit_code
