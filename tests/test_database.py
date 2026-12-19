from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.domain.models.entities import (
    AnalysisStatus, Assembly, DownloadJob, DownloadStatus, Organism, Project, Protein,
)
from app.infrastructure.database.repository import DatabaseRepository


class TestDatabaseRepository(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.sqlite3"
        self.repo = DatabaseRepository(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_project_crud_and_deduplication(self):
        p = self.repo.create_project(Project(name="Study 1", description="Test"))
        self.assertIsNotNone(p.id)
        org1 = self.repo.upsert_organism(Organism(project_id=p.id, user_input="E. coli", official_name="Escherichia coli", taxonomy_id=562))
        org2 = self.repo.upsert_organism(Organism(project_id=p.id, user_input="E. coli", official_name="Escherichia coli K-12", taxonomy_id=562))
        self.assertEqual(org1.id, org2.id)
        self.assertEqual(len(self.repo.list_organisms(p.id)), 1)

        asm1 = self.repo.upsert_assembly(Assembly(project_id=p.id, organism_id=org1.id, primary_accession="GCA_000005845.2", organism_name="Escherichia coli"))
        asm2 = self.repo.upsert_assembly(Assembly(project_id=p.id, organism_id=org1.id, primary_accession="GCA_000005845.2", organism_name="Escherichia coli", genome_size=4641652))
        self.assertEqual(asm1.id, asm2.id)
        self.assertEqual(self.repo.get_assembly(asm1.id).genome_size, 4641652)

    def test_wp_accession_indexing_and_backup(self):
        p = self.repo.create_project(Project(name="WP Study"))
        o = self.repo.upsert_organism(Organism(project_id=p.id, user_input="S. pneumoniae"))
        a = self.repo.upsert_assembly(Assembly(project_id=p.id, organism_id=o.id, primary_accession="GCF_000006885.1"))
        self.repo.bulk_upsert_proteins([
            Protein(project_id=p.id, assembly_id=a.id, protein_accession="WP_0001.1", wp_accession="WP_0001.1", protein_name="PspA", length=600, organism_name="S. pneumoniae", assembly_accession="GCF_000006885.1"),
            Protein(project_id=p.id, assembly_id=a.id, protein_accession="WP_0002.1", wp_accession="WP_0002.1", protein_name="Ply", length=471, organism_name="S. pneumoniae", assembly_accession="GCF_000006885.1"),
            Protein(project_id=p.id, assembly_id=a.id, protein_accession="NP_1234.1", wp_accession=None, protein_name="GyrA", length=800, organism_name="S. pneumoniae", assembly_accession="GCF_000006885.1"),
        ])
        self.assertEqual(len(self.repo.list_proteins(p.id)), 3)
        self.assertEqual(len(self.repo.list_wp_accessions(p.id)), 2)

        backup_path = self.repo.backup(Path(self.tmp.name) / "backups", label="unit")
        self.assertTrue(backup_path.exists())
        self.assertGreater(backup_path.stat().st_size, 0)

    def test_recovery_summary_detects_interrupted_jobs(self):
        p = self.repo.create_project(Project(name="Resume Study"))
        o = self.repo.upsert_organism(Organism(project_id=p.id, user_input="OrgA"))
        a = self.repo.upsert_assembly(Assembly(
            project_id=p.id, organism_id=o.id, primary_accession="GCF_1",
            download_status=DownloadStatus.COMPLETED, analysis_status=AnalysisStatus.PENDING,
        ))
        self.repo.upsert_download_job(DownloadJob(
            project_id=p.id, assembly_id=a.id, accession="GCF_2", asset_type="assembly_package", status=DownloadStatus.PAUSED
        ))
        summary = self.repo.get_recovery_summary(p.id)
        self.assertTrue(summary["has_resumable_work"])
        self.assertEqual(summary["incomplete_downloads"], 1)
        self.assertEqual(summary["pending_analyses"], 1)

    def test_v1_database_migrates_cleanly_without_db_source_error(self):
        v1_db = Path(self.tmp.name) / "legacy_v1.sqlite3"
        import sqlite3
        conn = sqlite3.connect(str(v1_db))
        conn.executescript("""
            CREATE TABLE projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                search_params_json TEXT DEFAULT '{}',
                is_archived INTEGER DEFAULT 0
            );
            CREATE TABLE organisms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                user_input TEXT NOT NULL,
                official_name TEXT,
                taxonomy_id INTEGER,
                strain TEXT,
                synonyms_json TEXT DEFAULT '[]',
                validation_status TEXT DEFAULT 'PENDING',
                created_at TEXT NOT NULL,
                UNIQUE(project_id, user_input)
            );
            CREATE TABLE assemblies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                organism_id INTEGER NOT NULL,
                genbank_accession TEXT,
                refseq_accession TEXT,
                primary_accession TEXT NOT NULL,
                organism_name TEXT DEFAULT '',
                taxonomy_id INTEGER,
                assembly_level TEXT,
                assembly_status TEXT,
                genome_size INTEGER,
                submitter TEXT,
                release_date TEXT,
                download_status TEXT DEFAULT 'PENDING',
                analysis_status TEXT DEFAULT 'PENDING',
                local_dir TEXT,
                metadata_json TEXT DEFAULT '{}',
                UNIQUE(project_id, primary_accession)
            );
            INSERT INTO projects (name, created_at, updated_at) VALUES ('Legacy', '2026-01-01', '2026-01-01');
            INSERT INTO organisms (project_id, user_input, official_name, created_at) VALUES (1, 'E. coli', 'Escherichia coli', '2026-01-01');
            INSERT INTO assemblies (project_id, organism_id, primary_accession, organism_name) VALUES (1, 1, 'GCA_000005845.2', 'Escherichia coli');
            INSERT INTO assemblies (project_id, organism_id, primary_accession, organism_name) VALUES (1, 1, 'GCF_000006885.1', 'Streptococcus pneumoniae');
        """)
        conn.commit()
        conn.close()

        migrated_repo = DatabaseRepository(v1_db)
        refseq_rows = migrated_repo.list_assemblies(1, db_source="RefSeq")
        genbank_rows = migrated_repo.list_assemblies(1, db_source="GenBank")
        self.assertEqual(len(refseq_rows), 1)
        self.assertEqual(refseq_rows[0].primary_accession, "GCF_000006885.1")
        self.assertEqual(len(genbank_rows), 1)
        self.assertEqual(genbank_rows[0].primary_accession, "GCA_000005845.2")
