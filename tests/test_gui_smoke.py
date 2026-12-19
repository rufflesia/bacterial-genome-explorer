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
    def test_v2_launcher_main_window_virtual_proteins_and_tab_ghost(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import tempfile
        from pathlib import Path
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication
        from app.bootstrap import load_stylesheet
        from app.core.application import ApplicationContext
        from app.domain.models.entities import DownloadJob, DownloadStatus, Protein
        from app.ui.dialogs.protein_search_dialog import ProteinSearchDialog, parse_protein_queries
        from app.ui.main_window import MainWindow
        from app.ui.project_launcher import ProjectLauncherDialog
        from app.ui.setup_wizard import SetupWizard

        parsed = parse_protein_queries("rpoB, gyrA\nPspA: pneumococcal surface protein A, pspA")
        self.assertEqual([p[0] for p in parsed], ["rpoB", "gyrA", "PspA"])

        app = QApplication.instance() or QApplication([])
        # Verify both Dark and Light stylesheets load cleanly
        self.assertIn("TopNavBar", load_stylesheet("dark"))
        self.assertIn("TopNavBar", load_stylesheet("light"))

        with tempfile.TemporaryDirectory() as td:
            ctx = ApplicationContext(config_dir=Path(td))
            wiz = SetupWizard(ctx)
            self.assertEqual(len(wiz.pageIds()), 5)
            wiz._enter_install_step([])
            self.assertTrue(wiz._install_ready_to_advance)

            launcher = ProjectLauncherDialog(ctx)
            self.assertGreaterEqual(launcher.proj_list.count(), 1)

            win = MainWindow(ctx)
            self.assertEqual(len(win.pages), 7)

            # Test GhostLineEdit Tab key completion in SearchPage!
            win.search_page.query_edit.setText("psp")
            tab_ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Tab, Qt.NoModifier)
            handled = win.search_page.query_edit.event(tab_ev)
            self.assertTrue(handled)
            self.assertEqual(win.search_page.query_edit.text(), "PspA")

            # Test virtual ProteinTableModel performance with 2,500 proteins + filtering
            _, asm = ctx.organism_service.register_organism_with_assembly(
                ctx.project_service.active_project_id,
                "GCF_000006885.1",
                {"primary_accession": "GCF_000006885.1", "db_source": "RefSeq", "organism_name": "Streptococcus pneumoniae TIGR4", "taxonomy_id": 170187},
                db_source="RefSeq",
            )
            bulk_prots = [
                {
                    "id": i + 1,
                    "project_id": ctx.project_service.active_project_id,
                    "assembly_id": asm.id,
                    "protein_accession": f"WP_{100000 + i}.1",
                    "wp_accession": f"WP_{100000 + i}.1",
                    "protein_name": "pneumococcal surface protein A" if i == 42 else f"hypothetical protein {i}",
                    "description": "",
                    "gene_name": "pspA" if i == 42 else None,
                    "locus_tag": None,
                    "length": 300,
                    "is_hypothetical": int(i != 42),
                    "sequence_file": None,
                    "organism_name": "Streptococcus pneumoniae TIGR4",
                    "assembly_accession": "GCF_000006885.1",
                }
                for i in range(2500)
            ]
            win.files_page.protein_model.set_data(bulk_prots, {})
            self.assertEqual(win.files_page.protein_model.rowCount(), 2500)
            win.files_page.protein_proxy.set_filter_query("pspA")
            self.assertEqual(win.files_page.protein_proxy.rowCount(), 1)
            # Verify readable column widths (never squished to '...')
            self.assertGreaterEqual(win.files_page.protein_view.columnWidth(1), 180)
            self.assertGreaterEqual(win.downloads_page.bio_table.columnWidth(5), 200)

            ctx.repo.upsert_download_job(DownloadJob(
                project_id=ctx.project_service.active_project_id,
                assembly_id=asm.id,
                accession="WP_000419283.1",
                asset_type="wp_protein_and_gene",
                category="protein",
                destination_path=str(Path(td)),
                status=DownloadStatus.COMPLETED,
            ))
            win.files_page.refresh()
            win.downloads_page.refresh()
            self.assertEqual(win.files_page.genome_table.rowCount(), 1)
            self.assertEqual(win.downloads_page.bio_table.rowCount(), 1)

            dlg = ProteinSearchDialog(ctx, ctx.project_service.active_project_id, [asm], win)
            dlg.close()
            launcher.close()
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
        self.assertNotEqual(observed["worker_thread"], gui_thread)
        self.assertEqual(observed["progress_thread"], gui_thread)
        self.assertEqual(observed["finished_thread"], gui_thread)
        host.close()
