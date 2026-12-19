from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from app.core.application import ApplicationContext
from app.domain.models.entities import DownloadStatus
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.infrastructure.ncbi.api_engine import NCBIAPIEngine, parse_ipg_table, select_best_ipg_locus


SAMPLE_IPG = (
    "Id\tSource\tNucleotide Accession\tStart\tStop\tStrand\tProtein\tProtein Name\tOrganism\tStrain\tAssembly\n"
    "100\tINSDC\tAE005672.3\t1000\t2200\t+\tAAK74300.1\tPspA\tStreptococcus pneumoniae\tTIGR4\tGCA_000006885.1\n"
    "100\tRefSeq\tNC_003028.3\t1000\t2200\t+\tWP_000419283.1\tPspA\tStreptococcus pneumoniae\tTIGR4\tGCF_000006885.1\n"
)


class TestWPProteinDownload(unittest.TestCase):
    def test_ipg_parsing_and_locus_selection(self):
        rows = parse_ipg_table(SAMPLE_IPG)
        self.assertEqual(len(rows), 2)

        best_default = select_best_ipg_locus(rows)
        self.assertIsNotNone(best_default)
        self.assertEqual(best_default["Assembly"], "GCF_000006885.1")
        self.assertEqual(best_default["Nucleotide Accession"], "NC_003028.3")

        best_pref = select_best_ipg_locus(rows, preferred_assembly="GCA_000006885.1")
        self.assertEqual(best_pref["Assembly"], "GCA_000006885.1")

    def test_download_wp_protein_and_coding_dna_logs_download_job(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = ApplicationContext(config_dir=root / "cfg")
            pid = ctx.project_service.active_project_id

            def fake_get_text(url, params=None, accept="text/plain"):
                p = params or {}
                if p.get("db") == "protein" and p.get("rettype") == "fasta":
                    return ">WP_000419283.1 surface protein PspA [Streptococcus pneumoniae]\nMNKKKMILTSLAS\n"
                if p.get("db") == "protein" and p.get("rettype") == "ipg":
                    return SAMPLE_IPG
                if p.get("db") == "nuccore" and p.get("rettype") == "fasta":
                    self.assertEqual(p.get("id"), "NC_003028.3")
                    self.assertEqual(p.get("seq_start"), "1000")
                    self.assertEqual(p.get("seq_stop"), "2200")
                    return ">NC_003028.3:1000-2200 pspA coding sequence\nATGAATAAGAAAAAAATGATTCTG\n"
                raise AssertionError(f"Unexpected call: {url} {p}")

            ctx.api_engine._get_text = MagicMock(side_effect=fake_get_text)
            ctx.api_engine.download_assembly = MagicMock(return_value={"genomic_fasta": root / "g.fna"})

            res = ctx.workflow_service.download_selected_wp_proteins(
                project_id=pid,
                items=[{
                    "wp_accession": "WP_000419283.1",
                    "protein_accession": "WP_000419283.1",
                    "assembly_accession": "GCF_000006885.1",
                }],
                include_full_genome=True,
            )

            self.assertEqual(res["succeeded"], 1)
            self.assertEqual(res["failed"], 0)
            saved_dir = Path(res["saved_dirs"][0])
            self.assertTrue((saved_dir / "WP_000419283.1_protein.faa").exists())
            self.assertTrue((saved_dir / "WP_000419283.1_coding_dna.fna").exists())
            self.assertTrue((saved_dir / "WP_000419283.1_ipg.tsv").exists())
            summary = json.loads((saved_dir / "WP_000419283.1_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["resolved_assembly"], "GCF_000006885.1")
            ctx.api_engine.download_assembly.assert_called_once()

            jobs = ctx.repo.list_downloads(pid)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].accession, "WP_000419283.1")
            self.assertEqual(jobs[0].status, DownloadStatus.COMPLETED)
            self.assertEqual(jobs[0].destination_path, str(saved_dir))
            ctx.shutdown()

    def test_reveal_in_file_manager_rejects_missing_path(self):
        self.assertFalse(reveal_in_file_manager("/nonexistent_bge_path_xyz/missing_dir/file.txt"))
