from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.analysis.file_inspector import (
    get_genomic_neighbors,
    read_file_preview,
    validate_local_bio_file,
)
from app.analysis.protein_dictionary import ProteinDictionary
from app.analysis.query_parser import (
    detect_query_type,
    parse_datasets_dsl,
    parse_multisearch_input,
    spreadsheet_to_multisearch_text,
)
from app.core.application import ApplicationContext
from app.domain.models.entities import DownloadStatus, ProteinFamily
from app.infrastructure.logging.error_catalog import diagnose_error
from app.reporting.table_builder import (
    TableBuilderConfig,
    build_custom_table,
    export_custom_table_csv,
    export_custom_table_excel,
)


class TestV2Features(unittest.TestCase):
    def test_protein_dictionary_ghost_hints_and_aliases(self):
        from app.analysis.protein_dictionary import apply_token_completion

        pd = ProteinDictionary(["customProtX", "50S ribosomal protein L2", "hypothetical protein"])
        # Consistent progressive typing: ps -> psp -> pspa -> PspA (never vanishes or jumps randomly!)
        s_ps = pd.suggest("ps")
        self.assertTrue(s_ps.can_tab_accept)
        self.assertTrue(s_ps.suggested_name.lower().startswith("ps"))

        s_psp = pd.suggest("psp")
        self.assertTrue(s_psp.can_tab_accept)
        self.assertEqual(s_psp.suggested_name, "PspA")

        s_pspa = pd.suggest("pspa")
        self.assertTrue(s_pspa.can_tab_accept)
        self.assertEqual(s_pspa.suggested_name, "PspA")

        # Typo sharing first letter stays on PspA / PspC (never jumps to unrelated descriptions)
        s_typo = pd.suggest("pspp")
        self.assertTrue(s_typo.can_tab_accept)
        self.assertIn("PspA", s_typo.ghost_hint)

        # Exact canonical keeps alias hint visible instead of vanishing
        s_alias = pd.suggest("cbpA")
        self.assertIn("PspC", s_alias.ghost_hint)

        # Tab replacement preserves preceding multi-search text
        completed = apply_token_completion("S. pneumoniae, GCF_000006885.1, protein: psp", "PspA")
        self.assertEqual(completed, "S. pneumoniae, GCF_000006885.1, protein: PspA")
        self.assertTrue(pd.is_known_protein("customProtX"))

    def test_query_detection_multisearch_dsl_and_csv_conversion(self):
        pd = ProteinDictionary()
        self.assertEqual(detect_query_type("GCF_000006885.1", pd), "genome_accession")
        self.assertEqual(detect_query_type("WP_000419283.1", pd), "protein_accession")
        self.assertEqual(detect_query_type("PRJNA57779", pd), "bioproject")
        self.assertEqual(detect_query_type("562", pd), "taxid")
        self.assertEqual(detect_query_type("pspA", pd), "protein_name")
        self.assertEqual(detect_query_type("Escherichia coli", pd), "organism_name")

        ms = parse_multisearch_input(
            'Streptococcus pneumoniae, GCF_000006885.1, protein: pspA spf2 "surface protein A"\n'
            "GCF_000005845.2\n"
        )
        self.assertEqual(len(ms), 2)
        self.assertEqual(ms[0].targets, ["Streptococcus pneumoniae", "GCF_000006885.1"])
        self.assertEqual(ms[0].proteins, ["pspA", "spf2", "surface protein A"])
        self.assertEqual(ms[1].targets, ["GCF_000005845.2"])

        cmd = parse_datasets_dsl(
            'summary genome taxon "Escherichia coli" --assembly-source RefSeq --assembly-level complete --annotated --limit 10'
        )
        self.assertEqual(cmd.action, "summary")
        self.assertEqual(cmd.assembly_source, "RefSeq")
        self.assertEqual(cmd.assembly_level, "complete_genome")
        self.assertTrue(cmd.annotated_only)
        self.assertEqual(cmd.limit, 10)

        with self.assertRaises(ValueError):
            parse_datasets_dsl("rm -rf /")

        with tempfile.TemporaryDirectory() as td:
            csv_in = Path(td) / "in.csv"
            csv_in.write_text("organism_name,assembly_accession,protein\nE. coli,GCF_000005845.2,rpoB;gyrA\n", encoding="utf-8")
            text, cols = spreadsheet_to_multisearch_text(csv_in)
            self.assertIn("GCF_000005845.2", text)
            self.assertIn("protein: rpoB gyrA", text)

    def test_local_file_validation_preview_and_gff_neighbors(self):
        sample_faa = Path(__file__).resolve().parent.parent / "sample_data" / "GCF_000006885.1_proteins.faa"
        val = validate_local_bio_file(sample_faa)
        self.assertTrue(val.valid)
        self.assertEqual(val.file_kind, "protein_fasta")
        self.assertEqual(val.record_count, 5)

        txt, has_more, next_line = read_file_preview(sample_faa, start_line=0, max_lines=3)
        self.assertTrue(has_more)
        self.assertEqual(next_line, 3)

        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.fasta"
            bad.write_text("NOT A FASTA FILE\nhello world\n", encoding="utf-8")
            self.assertFalse(validate_local_bio_file(bad).valid)

            gff = Path(td) / "test.gff3"
            gff.write_text(
                "##gff-version 3\n"
                "NC_1\tRefSeq\tCDS\t100\t200\t.\t+\t0\tlocus_tag=L1;gene=g1;product=p1;protein_id=WP_1\n"
                "NC_1\tRefSeq\tCDS\t250\t400\t.\t+\t0\tlocus_tag=L2;gene=pspA;product=PspA;protein_id=WP_2\n"
                "NC_1\tRefSeq\tCDS\t450\t600\t.\t-\t0\tlocus_tag=L3;gene=g3;product=p3;protein_id=WP_3\n",
                encoding="utf-8",
            )
            nbrs = get_genomic_neighbors(gff, protein_accession="WP_2", window=1)
            self.assertEqual(len(nbrs), 3)
            self.assertEqual(nbrs[1]["is_target"], "YES")

    def test_db_isolation_export_service_table_builder_and_logs(self):
        sample_dir = Path(__file__).resolve().parent.parent / "sample_data"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = ApplicationContext(config_dir=root / "cfg")
            proj = ctx.project_service.create_project("V2 Benchmark", "Testing v2 features", creator="Yusuf")

            # Add 1 RefSeq, 1 GenBank, and 1 Local import
            _, asm_ref = ctx.organism_service.register_organism_with_assembly(
                proj.id, "GCF_000006885.1",
                {"primary_accession": "GCF_000006885.1", "db_source": "RefSeq", "refseq_accession": "GCF_000006885.1",
                 "organism_name": "Streptococcus pneumoniae TIGR4", "taxonomy_id": 170187, "assembly_level": "Complete Genome"},
                db_source="RefSeq",
            )
            _, asm_gb = ctx.organism_service.register_organism_with_assembly(
                proj.id, "GCA_000005845.2",
                {"primary_accession": "GCA_000005845.2", "db_source": "GenBank", "genbank_accession": "GCA_000005845.2",
                 "organism_name": "Escherichia coli K-12", "taxonomy_id": 511145, "assembly_level": "Complete Genome"},
                db_source="GenBank",
            )
            asm_loc, kind, p_cnt = ctx.organism_service.import_existing_local_file(
                proj.id, sample_dir / "GCA_000006765.1_proteins.faa", Path(ctx.config.downloads_dir)
            )
            self.assertEqual(kind, "protein_fasta")
            self.assertEqual(p_cnt, 2)

            # Verify strict database separation
            self.assertEqual(len(ctx.repo.list_assemblies(proj.id, db_source="RefSeq")), 1)
            self.assertEqual(len(ctx.repo.list_assemblies(proj.id, db_source="GenBank")), 1)
            self.assertEqual(len(ctx.repo.list_assemblies(proj.id, db_source="Local")), 1)

            # Stage local files for asm_ref & asm_gb and run analysis
            d1 = Path(ctx.config.downloads_dir) / f"project_{proj.id}" / asm_ref.primary_accession
            d2 = Path(ctx.config.downloads_dir) / f"project_{proj.id}" / asm_gb.primary_accession
            d1.mkdir(parents=True, exist_ok=True)
            d2.mkdir(parents=True, exist_ok=True)
            (d1 / "protein.faa").write_text((sample_dir / "GCF_000006885.1_proteins.faa").read_text(encoding="utf-8"), encoding="utf-8")
            (d2 / "protein.faa").write_text((sample_dir / "GCF_000005845.2_proteins.faa").read_text(encoding="utf-8"), encoding="utf-8")
            ctx.repo.update_assembly_status(asm_ref.id, DownloadStatus.COMPLETED, local_dir=str(d1))
            ctx.repo.update_assembly_status(asm_gb.id, DownloadStatus.COMPLETED, local_dir=str(d2))

            ctx.workflow_service.ingest_protein_fasta(proj.id, asm_ref, d1 / "protein.faa")
            ctx.workflow_service.ingest_protein_fasta(proj.id, asm_gb, d2 / "protein.faa")

            f1 = ctx.repo.upsert_protein_family(ProteinFamily(project_id=proj.id, name="PspA", synonyms=["pspA"]))
            f2 = ctx.repo.upsert_protein_family(ProteinFamily(project_id=proj.id, name="rpoB", synonyms=[]))
            ctx.workflow_service.run_protein_analysis(proj.id, assembly_ids=[asm_ref.id, asm_gb.id], family_ids=[f1.id, f2.id])

            # Test ExportService (ZIP + phylogeny headers + versioned filename + manifest + downloads log)
            exp = ctx.export_service.export_project_files(
                proj.id, [asm_ref.id, asm_gb.id], root / "exports",
                as_zip=True, target_format=".fasta", phylogeny_headers=True,
            )
            self.assertTrue(Path(exp.output_path).exists())
            self.assertIn("V2_Benchmark_v1.zip", exp.output_path)
            with zipfile.ZipFile(exp.output_path, "r") as zf:
                self.assertIn("analysis_manifest.json", zf.namelist())
                manifest = json.loads(zf.read("analysis_manifest.json").decode("utf-8"))
                self.assertEqual(manifest["creator"], "Yusuf")

            # Second export auto-increments version to v2 (no collision)
            exp2 = ctx.export_service.export_project_files(
                proj.id, [asm_ref.id], root / "exports", as_zip=False, target_format=".txt"
            )
            self.assertIn("V2_Benchmark_v2", exp2.output_path)
            self.assertEqual(len(ctx.repo.list_downloads(proj.id, category="export")), 2)

            # Test Table Builder: Single-Genome mode vs Multi-Genome Copies + '/' mode
            m_single, h_single, r_single = build_custom_table(
                ctx.repo, proj.id, TableBuilderConfig(assembly_ids=[asm_ref.id])
            )
            self.assertEqual(m_single, "single_genome")
            self.assertIn("WP_Accession", h_single)
            self.assertEqual(len(r_single), 1)

            m_multi, h_multi, r_multi = build_custom_table(
                ctx.repo, proj.id,
                TableBuilderConfig(
                    assembly_ids=[asm_ref.id, asm_gb.id],
                    family_names=["PspA", "rpoB"],
                    multi_protein_mode="copies_slash",
                ),
            )
            self.assertEqual(m_multi, "multi_genome")
            self.assertIn("Total_Copies", h_multi)
            self.assertIn("PspA_WP_IDs", h_multi)
            self.assertEqual(len(r_multi), 2)

            csv_out = export_custom_table_csv(h_multi, r_multi, root / "custom.csv")
            xlsx_out = export_custom_table_excel(h_multi, r_multi, root / "custom.xlsx")
            self.assertTrue(csv_out.exists() and xlsx_out.exists())

            # Test Logs auto-pruning & error diagnosis
            exp_txt, sug_txt = diagnose_error("HTTP 429 Too Many Requests")
            self.assertIn("rate limit", exp_txt.lower())
            self.assertIn("api key", sug_txt.lower())
            for i in range(15):
                ctx.repo.add_app_log("INFO", "test", f"msg {i}", project_id=proj.id, max_entries=10)
            self.assertLessEqual(len(ctx.repo.list_app_logs(proj.id)), 10)

            ctx.shutdown()

    def test_oversized_single_line_preview_and_case_insensitive_family(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            huge_jsonl = root / "assembly_data_report.jsonl"
            huge_jsonl.write_text('{"huge":"' + ("A" * 500_000) + '"}\n{"second":"ok"}\n', encoding="utf-8")
            preview, has_more, next_ln = read_file_preview(huge_jsonl, start_line=0, max_lines=50, max_bytes=32768)
            self.assertLess(len(preview), 4000)
            self.assertIn("[line truncated for preview]", preview)

            ctx = ApplicationContext(config_dir=root / "cfg")
            pid = ctx.project_service.active_project_id
            f1 = ctx.repo.upsert_protein_family(ProteinFamily(project_id=pid, name="PspA", synonyms=["pneumococcal surface protein A"]))
            f2 = ctx.repo.upsert_protein_family(ProteinFamily(project_id=pid, name="pspA", synonyms=["pspA"]))
            self.assertEqual(f1.id, f2.id)
            self.assertEqual(len(ctx.repo.list_protein_families(pid)), 1)
            ctx.shutdown()
