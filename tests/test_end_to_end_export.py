from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock
import openpyxl

from app.core.application import ApplicationContext
from app.domain.models.entities import AnalysisStatus, DownloadStatus, MatchConfidence, ProteinFamily
from app.reporting.csv_exporter import export_project_to_csv_bundle
from app.reporting.excel_exporter import export_project_to_excel


class TestEndToEndWorkflowAndExport(unittest.TestCase):
    def test_full_offline_pipeline_and_excel_csv_generation(self):
        sample_dir = Path(__file__).resolve().parent.parent / "sample_data"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = ApplicationContext(config_dir=root / "cfg")
            ctx.config.data_dir = str(root / "data")
            ctx.config.db_path = str(root / "data" / "test.sqlite3")
            ctx.config.downloads_dir = str(root / "data" / "downloads")
            ctx.config.backup_dir = str(root / "data" / "backups")
            ctx.config.reports_dir = str(root / "data" / "reports")
            ctx.config.ensure_directories()
            ctx.repo = type(ctx.repo)(Path(ctx.config.db_path))
            ctx.project_service.repo = ctx.repo
            ctx.organism_service.repo = ctx.repo
            ctx.workflow_service.repo = ctx.repo
            ctx.workflow_service.downloads_dir = Path(ctx.config.downloads_dir)

            proj = ctx.project_service.create_project("Pneumococcal Virulence Benchmark", "Offline integration test")
            _, asm1 = ctx.organism_service.register_organism_with_assembly(
                proj.id, "Streptococcus pneumoniae TIGR4",
                {"primary_accession": "GCF_000006885.1", "genbank_accession": "GCA_000006885.1",
                 "refseq_accession": "GCF_000006885.1", "organism_name": "Streptococcus pneumoniae TIGR4",
                 "taxonomy_id": 170187, "assembly_level": "Complete Genome", "genome_size": 2160842}
            )
            _, asm2 = ctx.organism_service.register_organism_with_assembly(
                proj.id, "Escherichia coli K-12",
                {"primary_accession": "GCA_000005845.2", "genbank_accession": "GCA_000005845.2",
                 "refseq_accession": "GCF_000005845.2", "organism_name": "Escherichia coli str. K-12 substr. MG1655",
                 "taxonomy_id": 511145, "assembly_level": "Complete Genome", "genome_size": 4641652}
            )

            ctx.workflow_service.ingest_protein_fasta(proj.id, asm1, sample_dir / "GCF_000006885.1_proteins.faa")
            ctx.workflow_service.ingest_protein_fasta(proj.id, asm2, sample_dir / "GCF_000005845.2_proteins.faa")
            ctx.repo.update_assembly_status(asm1.id, download_status=DownloadStatus.COMPLETED)
            ctx.repo.update_assembly_status(asm2.id, download_status=DownloadStatus.COMPLETED)

            for name, syns in [
                ("PspA", ["pneumococcal surface protein A", "pspA"]),
                ("PspC", ["CbpA", "choline binding protein A"]),
                ("Ply", ["pneumolysin", "ply"]),
                ("PsaA", ["psaA"]),
            ]:
                ctx.repo.upsert_protein_family(ProteinFamily(project_id=proj.id, name=name, synonyms=syns))

            run1 = ctx.workflow_service.run_protein_analysis(proj.id, enable_annotation=True, incremental=True)
            self.assertEqual(run1.completed_assemblies, 2)
            self.assertEqual(run1.failed_assemblies, 0)

            # Adding a NEW protein and searching selected assembly_ids must NOT be skipped
            fam_rpob = ctx.repo.upsert_protein_family(ProteinFamily(project_id=proj.id, name="rpoB", synonyms=["RNA polymerase subunit beta"]))
            run_sel = ctx.workflow_service.run_protein_analysis(
                proj.id, enable_annotation=True, assembly_ids=[asm2.id], family_ids=[fam_rpob.id], incremental=False
            )
            self.assertEqual(run_sel.completed_assemblies, 1)
            ecoli_matches = ctx.repo.list_protein_matches(proj.id, assembly_ids=[asm2.id])
            self.assertTrue(any(m.family_name == "rpoB" for m in ecoli_matches))

            xlsx = export_project_to_excel(ctx.repo, proj.id, root / "Bacterial_Genome_Analysis.xlsx")
            self.assertTrue(xlsx.exists())
            wb = openpyxl.load_workbook(xlsx)
            self.assertEqual(wb.sheetnames, ["Summary", "Protein_Details", "All_WP_IDs", "Validation", "Statistics", "Errors"])
            headers = [c.value for c in wb["Summary"][1]]
            self.assertIn("PspA_Present", headers)
            self.assertIn("PspA_WP_IDs", headers)
            self.assertIn("PspA_Confidence", headers)
            self.assertFalse(any("sequence" in str(h).lower() for h in headers))

            csvs = export_project_to_csv_bundle(ctx.repo, proj.id, root / "csv")
            self.assertEqual(len(csvs), 5)
            self.assertTrue(csvs["summary"].read_bytes().startswith(b"\xef\xbb\xbf"))
            ctx.shutdown()

    def test_auto_download_prefers_refseq_and_clears_stale_analysis_failed(self):
        sample_faa = Path(__file__).resolve().parent.parent / "sample_data" / "GCF_000005845.2_proteins.faa"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = ApplicationContext(config_dir=root / "cfg")
            proj = ctx.project_service.get_active_project()
            self.assertIsNotNone(proj)  # Default project auto-created on startup!

            _, asm = ctx.organism_service.register_organism_with_assembly(
                proj.id, "GCA_000005845.2",
                {"primary_accession": "GCA_000005845.2", "genbank_accession": "GCA_000005845.2",
                 "refseq_accession": "GCF_000005845.2", "organism_name": "Escherichia coli K-12", "taxonomy_id": 511145}
            )
            fam = ctx.repo.upsert_protein_family(ProteinFamily(project_id=proj.id, name="rpoB", synonyms=[]))

            # 1) Simulate failure when auto_download_missing=False
            run_fail = ctx.workflow_service.run_protein_analysis(
                proj.id, assembly_ids=[asm.id], family_ids=[fam.id], auto_download_missing=False
            )
            self.assertEqual(run_fail.status, AnalysisStatus.FAILED)
            self.assertTrue(any(m.confidence == MatchConfidence.ANALYSIS_FAILED for m in ctx.repo.list_protein_matches(proj.id)))

            # 2) Now mock download_proteins: verify it tries RefSeq GCF_ first and clears stale ANALYSIS_FAILED
            called_accessions = []

            def fake_dl_prot(acc, dest_dir, task_handle=None, on_progress=None):
                called_accessions.append(acc)
                out = Path(dest_dir) / "protein.faa"
                shutil.copy2(sample_faa, out)
                return out, "api"

            ctx.ncbi_manager.download_proteins = MagicMock(side_effect=fake_dl_prot)
            run_ok = ctx.workflow_service.run_protein_analysis(
                proj.id, assembly_ids=[asm.id], family_ids=[fam.id], auto_download_missing=True
            )
            self.assertEqual(run_ok.status, AnalysisStatus.COMPLETED)
            self.assertEqual(called_accessions[0], "GCF_000005845.2")
            matches = ctx.repo.list_protein_matches(proj.id, assembly_ids=[asm.id])
            self.assertFalse(any(m.confidence == MatchConfidence.ANALYSIS_FAILED for m in matches))
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].wp_accession, "WP_000018290.1")
            ctx.shutdown()
