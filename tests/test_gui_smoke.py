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
    def test_main_window_explorer_and_setup_wizard_construct(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QApplication
        from app.core.application import ApplicationContext
        from app.domain.models.entities import DownloadJob, DownloadStatus
        from app.ui.dialogs.protein_search_dialog import ProteinSearchDialog, parse_protein_queries
        from app.ui.main_window import MainWindow
        from app.ui.setup_wizard import SetupWizard

        parsed = parse_protein_queries("rpoB, gyrA\nPspA: pneumococcal surface protein A, pspA")
        self.assertEqual([p[0] for p in parsed], ["rpoB", "gyrA", "PspA"])
        self.assertEqual(parsed[2][1], ["pneumococcal surface protein A", "pspA"])

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            ctx = ApplicationContext(config_dir=Path(td))
            wiz = SetupWizard(ctx)
            self.assertEqual(len(wiz.pageIds()), 5)
            wiz._enter_install_step([])
            self.assertEqual(wiz.install_table.rowCount(), 1)
            self.assertTrue(wiz._install_ready_to_advance)

            win = MainWindow(ctx)
            self.assertEqual(win.nav.count(), 8)
            self.assertIsNotNone(ctx.project_service.active_project_id)

            _, asm = ctx.organism_service.register_organism_with_assembly(
                ctx.project_service.active_project_id,
                "GCF_000006885.1",
                {"primary_accession": "GCF_000006885.1", "organism_name": "Streptococcus pneumoniae TIGR4", "taxonomy_id": 170187},
            )
            ctx.repo.upsert_download_job(DownloadJob(
                project_id=ctx.project_service.active_project_id,
                assembly_id=asm.id,
                accession="WP_000419283.1",
                asset_type="wp_protein_and_gene",
                destination_path=str(Path(td)),
                status=DownloadStatus.COMPLETED,
            ))
            win.explorer_page.refresh()
            win.downloads_page.refresh()
            self.assertEqual(win.explorer_page.bacteria_table.rowCount(), 1)
            self.assertEqual(win.downloads_page.table.rowCount(), 1)
            self.assertIsNotNone(win.downloads_page.table.cellWidget(0, 5))

            dlg = ProteinSearchDialog(ctx, ctx.project_service.active_project_id, [asm], win)
            dlg.close()
            win.close()
            wiz.close()
            ctx.shutdown()

    def test_qthread_callbacks_always_run_on_gui_main_thread(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QEventLoop, QThread, QTimer
        from PySide6.QtWidgets import QApplication, QWidget
        from app.ui.qt_worker import run_in_qthread

        app = QApplication.instance() or QApplication([])
        gui_thread = app.thread()
        host = QWidget()
        loop = QEventLoop()

        observed = {"worker_thread": None, "progress_thread": None, "finished_thread": None, "result": None}

        def bg_work(emit):
            observed["worker_thread"] = QThread.currentThread()
            emit(50.0, "halfway")
            return "ok"

        def on_prog(pct, msg):
            observed["progress_thread"] = QThread.currentThread()

        def on_done(res):
            observed["finished_thread"] = QThread.currentThread()
            observed["result"] = res
            loop.quit()

        def on_err(err):
            loop.quit()
            self.fail(f"Unexpected worker error: {err}")

        t = run_in_qthread(host, bg_work, on_done, on_err, on_progress=on_prog)
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        t.wait(2000)

        self.assertEqual(observed["result"], "ok")
        self.assertIsNotNone(observed["worker_thread"])
        self.assertNotEqual(observed["worker_thread"], gui_thread)
        self.assertEqual(observed["progress_thread"], gui_thread)
        self.assertEqual(observed["finished_thread"], gui_thread)
        host.close()
