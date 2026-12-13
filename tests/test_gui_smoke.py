from __future__ import annotations

import os
import unittest

try:
    import PySide6  # noqa: F401
    HAS_PYSIDE6 = True
except ImportError:
    HAS_PYSIDE6 = False


@unittest.skipUnless(HAS_PYSIDE6, "GUI smoke test skipped: PySide6 not installed in this headless environment")
class TestGuiSmoke(unittest.TestCase):
    def test_main_window_and_setup_wizard_construct(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QApplication
        from app.core.application import ApplicationContext
        from app.ui.main_window import MainWindow
        from app.ui.setup_wizard import SetupWizard

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            ctx = ApplicationContext(config_dir=Path(td))
            wiz = SetupWizard(ctx)
            self.assertEqual(len(wiz.pageIds()), 10)
            win = MainWindow(ctx)
            self.assertEqual(win.nav.count(), 12)
            win.close()
            wiz.close()
            ctx.shutdown()
