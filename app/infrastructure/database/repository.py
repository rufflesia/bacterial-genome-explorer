from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.domain.models.entities import (
    AnalysisRun,
    AnalysisStatus,
    Assembly,
    ComponentRecord,
    ComponentStatus,
    DownloadJob,
    DownloadStatus,
    LogEntry,
    MatchConfidence,
    MatchMethod,
    Organism,
    Project,
    Protein,
    ProteinFamily,
    ProteinMatch,
    ValidationResult,
    utc_now_iso,
)
from app.infrastructure.database.schema import INDEX_SQL, SCHEMA_SQL, SCHEMA_VERSION
from app.infrastructure.logging.error_catalog import diagnose_error


class DatabaseRepository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_db(self) -> None:
        with self.connection() as conn:
            conn.executescript(SCHEMA_SQL)
            self._migrate_db(conn)
            conn.executescript(INDEX_SQL)

    def _table_columns(self, conn: sqlite3.Connection, table: str) -> set[str]:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {r["name"] for r in rows}

    def _migrate_db(self, conn: sqlite3.Connection) -> None:
        migrations = [
            ("projects", "creator", "TEXT DEFAULT ''"),
            ("projects", "export_version", "INTEGER DEFAULT 1"),
            ("assemblies", "db_source", "TEXT DEFAULT 'RefSeq'"),
            ("assemblies", "accessed_at", "TEXT DEFAULT ''"),
            ("proteins", "is_hypothetical", "INTEGER DEFAULT 0"),
            ("protein_matches", "is_hypothetical", "INTEGER DEFAULT 0"),
            ("downloads", "category", "TEXT DEFAULT 'genome'"),
            ("downloads", "relative_path", "TEXT"),
        ]
        added_db_source = False
        for table, col, ddl in migrations:
            cols = self._table_columns(conn, table)
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
                if table == "assemblies" and col == "db_source":
                    added_db_source = True
        if added_db_source:
            conn.execute("UPDATE assemblies SET db_source='GenBank' WHERE primary_accession LIKE 'GCA_%'")
            conn.execute("UPDATE assemblies SET db_source='RefSeq' WHERE primary_accession LIKE 'GCF_%'")
            conn.execute("UPDATE assemblies SET db_source='Local' WHERE primary_accession LIKE 'LOCAL_%'")
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def backup(self, backup_dir: Path, label: str = "backup") -> Path:
        backup_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        dest = backup_dir / f"bge_{label}_{ts}.sqlite3"
        with self.connection() as src:
            dst = sqlite3.connect(str(dest))
            try:
                src.backup(dst)
            finally:
                dst.close()
        return dest

    def create_project(self, project: Project) -> Project:
        now = utc_now_iso()
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO projects (name, description, creator, export_version, created_at, updated_at, search_params_json, is_archived)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project.name,
                    project.description,
                    project.creator,
                    project.export_version,
                    project.created_at or now,
                    now,
                    json.dumps(project.search_params),
                    int(project.is_archived),
                ),
            )
            project.id = cur.lastrowid
        return project

    def list_projects(self, include_archived: bool = False) -> List[Project]:
        q = "SELECT * FROM projects"
        if not include_archived:
            q += " WHERE is_archived = 0"
        q += " ORDER BY updated_at DESC"
        with self.connection() as conn:
            rows = conn.execute(q).fetchall()
        return [self._row_to_project(r) for r in rows]

    def get_project(self, project_id: int) -> Optional[Project]:
        with self.connection() as conn:
            r = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._row_to_project(r) if r else None

    def update_project(self, project: Project) -> None:
        assert project.id is not None
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE projects
                SET name=?, description=?, creator=?, export_version=?, updated_at=?, search_params_json=?, is_archived=?
                WHERE id=?
                """,
                (
                    project.name,
                    project.description,
                    project.creator,
                    project.export_version,
                    utc_now_iso(),
                    json.dumps(project.search_params),
                    int(project.is_archived),
                    project.id,
                ),
            )

    def increment_project_export_version(self, project_id: int) -> int:
        with self.connection() as conn:
            row = conn.execute("SELECT export_version FROM projects WHERE id=?", (project_id,)).fetchone()
            cur_ver = int(row["export_version"] or 1) if row else 1
            next_ver = cur_ver + 1
            conn.execute("UPDATE projects SET export_version=?, updated_at=? WHERE id=?", (next_ver, utc_now_iso(), project_id))
            return cur_ver

    def delete_project(self, project_id: int) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def _row_to_project(self, r: sqlite3.Row) -> Project:
        keys = r.keys()
        return Project(
            id=r["id"],
            name=r["name"],
            description=r["description"],
            creator=r["creator"] if "creator" in keys and r["creator"] is not None else "",
            export_version=int(r["export_version"] or 1) if "export_version" in keys else 1,
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            search_params=json.loads(r["search_params_json"] or "{}"),
            is_archived=bool(r["is_archived"]),
        )

    def upsert_organism(self, org: Organism) -> Organism:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO organisms
                (project_id, user_input, official_name, taxonomy_id, strain, synonyms_json, validation_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, user_input) DO UPDATE SET
                    official_name=COALESCE(excluded.official_name, organisms.official_name),
                    taxonomy_id=COALESCE(excluded.taxonomy_id, organisms.taxonomy_id),
                    strain=COALESCE(excluded.strain, organisms.strain),
                    synonyms_json=excluded.synonyms_json,
                    validation_status=excluded.validation_status
                """,
                (
                    org.project_id,
                    org.user_input,
                    org.official_name,
                    org.taxonomy_id,
                    org.strain,
                    json.dumps(org.synonyms),
                    org.validation_status,
                    org.created_at,
                ),
            )
            row = conn.execute(
                "SELECT id FROM organisms WHERE project_id=? AND user_input=?",
                (org.project_id, org.user_input),
            ).fetchone()
            org.id = row["id"]
        return org

    def list_organisms(self, project_id: int) -> List[Organism]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM organisms WHERE project_id=? ORDER BY id DESC", (project_id,)
            ).fetchall()
        return [
            Organism(
                id=r["id"],
                project_id=r["project_id"],
                user_input=r["user_input"],
                official_name=r["official_name"],
                taxonomy_id=r["taxonomy_id"],
                strain=r["strain"],
                synonyms=json.loads(r["synonyms_json"] or "[]"),
                validation_status=r["validation_status"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def _infer_db_source(self, asm: Assembly) -> str:
        if asm.db_source in ("RefSeq", "GenBank", "Local"):
            if asm.db_source == "Local":
                return "Local"
            if asm.primary_accession.startswith("GCA_") and asm.db_source == "RefSeq" and not asm.refseq_accession:
                return "GenBank"
            return asm.db_source
        if asm.primary_accession.startswith("GCF_"):
            return "RefSeq"
        if asm.primary_accession.startswith("GCA_"):
            return "GenBank"
        return "Local"

    def upsert_assembly(self, asm: Assembly) -> Assembly:
        db_src = self._infer_db_source(asm)
        accessed = asm.accessed_at or utc_now_iso()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO assemblies (
                    project_id, organism_id, db_source, genbank_accession, refseq_accession,
                    primary_accession, organism_name, taxonomy_id, assembly_level,
                    assembly_status, genome_size, submitter, release_date, accessed_at,
                    download_status, analysis_status, local_dir, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, primary_accession) DO UPDATE SET
                    db_source=excluded.db_source,
                    genbank_accession=COALESCE(excluded.genbank_accession, assemblies.genbank_accession),
                    refseq_accession=COALESCE(excluded.refseq_accession, assemblies.refseq_accession),
                    organism_name=excluded.organism_name,
                    taxonomy_id=COALESCE(excluded.taxonomy_id, assemblies.taxonomy_id),
                    assembly_level=COALESCE(excluded.assembly_level, assemblies.assembly_level),
                    assembly_status=COALESCE(excluded.assembly_status, assemblies.assembly_status),
                    genome_size=COALESCE(excluded.genome_size, assemblies.genome_size),
                    submitter=COALESCE(excluded.submitter, assemblies.submitter),
                    release_date=COALESCE(excluded.release_date, assemblies.release_date),
                    accessed_at=COALESCE(NULLIF(excluded.accessed_at, ''), assemblies.accessed_at),
                    download_status=excluded.download_status,
                    analysis_status=excluded.analysis_status,
                    local_dir=COALESCE(excluded.local_dir, assemblies.local_dir),
                    metadata_json=excluded.metadata_json
                """,
                (
                    asm.project_id,
                    asm.organism_id,
                    db_src,
                    asm.genbank_accession,
                    asm.refseq_accession,
                    asm.primary_accession,
                    asm.organism_name,
                    asm.taxonomy_id,
                    asm.assembly_level,
                    asm.assembly_status,
                    asm.genome_size,
                    asm.submitter,
                    asm.release_date,
                    accessed,
                    asm.download_status.value,
                    asm.analysis_status.value,
                    asm.local_dir,
                    json.dumps(asm.metadata_json),
                ),
            )
            row = conn.execute(
                "SELECT id FROM assemblies WHERE project_id=? AND primary_accession=?",
                (asm.project_id, asm.primary_accession),
            ).fetchone()
            asm.id = row["id"]
            asm.db_source = db_src
        return asm

    def list_assemblies(self, project_id: int, db_source: Optional[str] = None) -> List[Assembly]:
        q = "SELECT * FROM assemblies WHERE project_id=?"
        params: List[Any] = [project_id]
        if db_source and db_source != "ALL":
            q += " AND db_source=?"
            params.append(db_source)
        q += " ORDER BY id ASC"
        with self.connection() as conn:
            rows = conn.execute(q, params).fetchall()
        return [self._row_to_assembly(r) for r in rows]

    def get_assembly(self, assembly_id: int) -> Optional[Assembly]:
        with self.connection() as conn:
            r = conn.execute("SELECT * FROM assemblies WHERE id=?", (assembly_id,)).fetchone()
        return self._row_to_assembly(r) if r else None

    def delete_assembly(self, assembly_id: int) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM assemblies WHERE id=?", (assembly_id,))

    def clear_assembly_matches(
        self,
        project_id: int,
        assembly_id: int,
        family_ids: Optional[List[int]] = None,
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                "DELETE FROM protein_matches WHERE project_id=? AND assembly_id=? AND confidence='ANALYSIS_FAILED'",
                (project_id, assembly_id),
            )
            if family_ids:
                placeholders = ",".join("?" for _ in family_ids)
                conn.execute(
                    f"DELETE FROM protein_matches WHERE project_id=? AND assembly_id=? AND family_id IN ({placeholders})",
                    [project_id, assembly_id, *family_ids],
                )
            else:
                conn.execute(
                    "DELETE FROM protein_matches WHERE project_id=? AND assembly_id=?",
                    (project_id, assembly_id),
                )

    def update_assembly_status(
        self,
        assembly_id: int,
        download_status: Optional[DownloadStatus] = None,
        analysis_status: Optional[AnalysisStatus] = None,
        local_dir: Optional[str] = None,
    ) -> None:
        sets: List[str] = []
        vals: List[Any] = []
        if download_status is not None:
            sets.append("download_status=?")
            vals.append(download_status.value)
        if analysis_status is not None:
            sets.append("analysis_status=?")
            vals.append(analysis_status.value)
        if local_dir is not None:
            sets.append("local_dir=?")
            vals.append(local_dir)
        if not sets:
            return
        vals.append(assembly_id)
        with self.connection() as conn:
            conn.execute(f"UPDATE assemblies SET {', '.join(sets)} WHERE id=?", vals)

    def _row_to_assembly(self, r: sqlite3.Row) -> Assembly:
        keys = r.keys()
        acc = r["primary_accession"]
        default_src = "RefSeq" if acc.startswith("GCF_") else ("GenBank" if acc.startswith("GCA_") else "Local")
        return Assembly(
            id=r["id"],
            project_id=r["project_id"],
            organism_id=r["organism_id"],
            db_source=(r["db_source"] if "db_source" in keys and r["db_source"] else default_src),
            genbank_accession=r["genbank_accession"],
            refseq_accession=r["refseq_accession"],
            primary_accession=acc,
            organism_name=r["organism_name"],
            taxonomy_id=r["taxonomy_id"],
            assembly_level=r["assembly_level"],
            assembly_status=r["assembly_status"],
            genome_size=r["genome_size"],
            submitter=r["submitter"],
            release_date=r["release_date"],
            accessed_at=(r["accessed_at"] if "accessed_at" in keys and r["accessed_at"] else ""),
            download_status=DownloadStatus(r["download_status"]),
            analysis_status=AnalysisStatus(r["analysis_status"]),
            local_dir=r["local_dir"],
            metadata_json=json.loads(r["metadata_json"] or "{}"),
        )

    def bulk_upsert_proteins(self, proteins: List[Protein]) -> int:
        if not proteins:
            return 0
        with self.connection() as conn:
            for p in proteins:
                is_hyp = int(p.is_hypothetical or ("hypothetical" in (p.protein_name or "").lower()))
                conn.execute(
                    """
                    INSERT INTO proteins (
                        project_id, assembly_id, protein_accession, wp_accession,
                        protein_name, description, gene_name, locus_tag,
                        length, is_hypothetical, sequence_file, organism_name, assembly_accession
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id, assembly_id, protein_accession) DO UPDATE SET
                        wp_accession=COALESCE(excluded.wp_accession, proteins.wp_accession),
                        protein_name=excluded.protein_name,
                        description=excluded.description,
                        gene_name=COALESCE(excluded.gene_name, proteins.gene_name),
                        locus_tag=COALESCE(excluded.locus_tag, proteins.locus_tag),
                        length=excluded.length,
                        is_hypothetical=excluded.is_hypothetical,
                        sequence_file=COALESCE(excluded.sequence_file, proteins.sequence_file)
                    """,
                    (
                        p.project_id,
                        p.assembly_id,
                        p.protein_accession,
                        p.wp_accession,
                        p.protein_name,
                        p.description,
                        p.gene_name,
                        p.locus_tag,
                        p.length,
                        is_hyp,
                        p.sequence_file,
                        p.organism_name,
                        p.assembly_accession,
                    ),
                )
                row = conn.execute(
                    "SELECT id FROM proteins WHERE project_id=? AND assembly_id=? AND protein_accession=?",
                    (p.project_id, p.assembly_id, p.protein_accession),
                ).fetchone()
                p.id = row["id"]
                if p.wp_accession and p.wp_accession.startswith("WP_"):
                    conn.execute(
                        """
                        INSERT INTO wp_accessions (
                            project_id, assembly_id, protein_id, wp_accession,
                            protein_name, gene_name, organism_name, assembly_accession
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(project_id, assembly_id, wp_accession) DO UPDATE SET
                            protein_name=excluded.protein_name,
                            gene_name=COALESCE(excluded.gene_name, wp_accessions.gene_name)
                        """,
                        (
                            p.project_id,
                            p.assembly_id,
                            p.id,
                            p.wp_accession,
                            p.protein_name,
                            p.gene_name,
                            p.organism_name,
                            p.assembly_accession,
                        ),
                    )
        return len(proteins)

    def list_proteins(
        self,
        project_id: int,
        assembly_id: Optional[int] = None,
        db_source: Optional[str] = None,
    ) -> List[Protein]:
        if db_source and db_source != "ALL":
            q = """
            SELECT p.* FROM proteins p
            JOIN assemblies a ON a.id = p.assembly_id
            WHERE p.project_id=? AND a.db_source=?
            """
            params: List[Any] = [project_id, db_source]
            if assembly_id is not None:
                q += " AND p.assembly_id=?"
                params.append(assembly_id)
            q += " ORDER BY p.id ASC"
        else:
            q = "SELECT * FROM proteins WHERE project_id=?"
            params = [project_id]
            if assembly_id is not None:
                q += " AND assembly_id=?"
                params.append(assembly_id)
            q += " ORDER BY id ASC"
        with self.connection() as conn:
            rows = conn.execute(q, params).fetchall()
        return [
            Protein(
                id=r["id"],
                project_id=r["project_id"],
                assembly_id=r["assembly_id"],
                protein_accession=r["protein_accession"],
                wp_accession=r["wp_accession"],
                protein_name=r["protein_name"],
                description=r["description"],
                gene_name=r["gene_name"],
                locus_tag=r["locus_tag"],
                length=r["length"],
                is_hypothetical=bool(r["is_hypothetical"]) if "is_hypothetical" in r.keys() else ("hypothetical" in (r["protein_name"] or "").lower()),
                sequence_file=r["sequence_file"],
                organism_name=r["organism_name"],
                assembly_accession=r["assembly_accession"],
            )
            for r in rows
        ]

    def list_proteins_light(
        self, project_id: int, assembly_id: int
    ) -> List[Dict[str, Any]]:
        """Ultra-fast lightweight protein fetch for UI table models (avoids Pydantic overhead on 5,000+ rows)."""
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, project_id, assembly_id, protein_accession, wp_accession,
                       protein_name, description, gene_name, locus_tag, length,
                       is_hypothetical, sequence_file, organism_name, assembly_accession
                FROM proteins
                WHERE project_id=? AND assembly_id=?
                ORDER BY id ASC
                """,
                (project_id, assembly_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_distinct_protein_terms(self, project_id: Optional[int] = None) -> List[str]:
        where = " WHERE project_id=?" if project_id is not None else ""
        params = [project_id] if project_id is not None else []
        terms: List[str] = []
        with self.connection() as conn:
            for r in conn.execute(f"SELECT DISTINCT gene_name FROM proteins{where} AND gene_name IS NOT NULL" if where else "SELECT DISTINCT gene_name FROM proteins WHERE gene_name IS NOT NULL", params).fetchall():
                if r[0]:
                    terms.append(str(r[0]))
            for r in conn.execute(f"SELECT DISTINCT protein_name FROM proteins{where} LIMIT 500", params).fetchall():
                if r[0] and "hypothetical" not in str(r[0]).lower():
                    terms.append(str(r[0]))
            for r in conn.execute(f"SELECT DISTINCT name FROM protein_families{where}", params).fetchall():
                if r[0]:
                    terms.append(str(r[0]))
        return terms

    def list_wp_accessions(
        self, project_id: int, assembly_ids: Optional[List[int]] = None
    ) -> List[Dict[str, Any]]:
        q = "SELECT * FROM wp_accessions WHERE project_id=?"
        params: List[Any] = [project_id]
        if assembly_ids:
            placeholders = ",".join("?" for _ in assembly_ids)
            q += f" AND assembly_id IN ({placeholders})"
            params.extend(assembly_ids)
        q += " ORDER BY assembly_accession, wp_accession"
        with self.connection() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def upsert_protein_family(self, fam: ProteinFamily) -> ProteinFamily:
        with self.connection() as conn:
            existing = conn.execute(
                "SELECT id, name, synonyms_json FROM protein_families WHERE project_id=? AND LOWER(name)=LOWER(?)",
                (fam.project_id, fam.name.strip()),
            ).fetchone()
            if existing:
                old_syns = json.loads(existing["synonyms_json"] or "[]")
                merged_syns = list(dict.fromkeys([*old_syns, *fam.synonyms]))
                conn.execute(
                    """
                    UPDATE protein_families
                    SET synonyms_json=?,
                        description=CASE WHEN ?!='' THEN ? ELSE description END,
                        reference_fasta=COALESCE(?, reference_fasta),
                        hmm_profile_path=COALESCE(?, hmm_profile_path),
                        evalue_threshold=?, identity_threshold=?, coverage_threshold=?
                    WHERE id=?
                    """,
                    (
                        json.dumps(merged_syns),
                        fam.description, fam.description,
                        fam.reference_fasta, fam.hmm_profile_path,
                        fam.evalue_threshold, fam.identity_threshold, fam.coverage_threshold,
                        existing["id"],
                    ),
                )
                fam.id = existing["id"]
                fam.name = existing["name"]
                fam.synonyms = merged_syns
                return fam

            cur = conn.execute(
                """
                INSERT INTO protein_families (
                    project_id, name, synonyms_json, description, reference_fasta,
                    hmm_profile_path, evalue_threshold, identity_threshold, coverage_threshold
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fam.project_id,
                    fam.name.strip(),
                    json.dumps(fam.synonyms),
                    fam.description,
                    fam.reference_fasta,
                    fam.hmm_profile_path,
                    fam.evalue_threshold,
                    fam.identity_threshold,
                    fam.coverage_threshold,
                ),
            )
            fam.id = cur.lastrowid
        return fam

    def list_protein_families(self, project_id: int) -> List[ProteinFamily]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM protein_families WHERE project_id=? ORDER BY name ASC", (project_id,)
            ).fetchall()
        return [
            ProteinFamily(
                id=r["id"],
                project_id=r["project_id"],
                name=r["name"],
                synonyms=json.loads(r["synonyms_json"] or "[]"),
                description=r["description"],
                reference_fasta=r["reference_fasta"],
                hmm_profile_path=r["hmm_profile_path"],
                evalue_threshold=r["evalue_threshold"],
                identity_threshold=r["identity_threshold"],
                coverage_threshold=r["coverage_threshold"],
            )
            for r in rows
        ]

    def delete_protein_family(self, family_id: int) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM protein_families WHERE id=?", (family_id,))

    def create_analysis_run(self, run: AnalysisRun) -> AnalysisRun:
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO analysis_runs (
                    project_id, status, started_at, finished_at, methods_json,
                    parameters_json, total_assemblies, completed_assemblies,
                    failed_assemblies, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.project_id,
                    run.status.value,
                    run.started_at,
                    run.finished_at,
                    json.dumps(run.methods_enabled),
                    json.dumps(run.parameters),
                    run.total_assemblies,
                    run.completed_assemblies,
                    run.failed_assemblies,
                    run.error_message,
                ),
            )
            run.id = cur.lastrowid
        return run

    def update_analysis_run(self, run: AnalysisRun) -> None:
        assert run.id is not None
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE analysis_runs
                SET status=?, finished_at=?, total_assemblies=?, completed_assemblies=?,
                    failed_assemblies=?, error_message=?
                WHERE id=?
                """,
                (
                    run.status.value,
                    run.finished_at,
                    run.total_assemblies,
                    run.completed_assemblies,
                    run.failed_assemblies,
                    run.error_message,
                    run.id,
                ),
            )

    def bulk_upsert_matches(self, matches: List[ProteinMatch]) -> int:
        if not matches:
            return 0
        with self.connection() as conn:
            for m in matches:
                is_hyp = int(m.is_hypothetical or ("hypothetical" in (m.protein_name or "").lower()))
                conn.execute(
                    """
                    INSERT INTO protein_matches (
                        project_id, analysis_run_id, assembly_id, protein_id, family_id,
                        family_name, protein_name, protein_accession, wp_accession,
                        gene_name, protein_length, is_hypothetical, match_method, identity, coverage,
                        evalue, bit_score, domain_hit, confidence, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id, assembly_id, family_id, protein_accession, match_method) DO UPDATE SET
                        analysis_run_id=excluded.analysis_run_id,
                        protein_name=excluded.protein_name,
                        wp_accession=COALESCE(excluded.wp_accession, protein_matches.wp_accession),
                        gene_name=COALESCE(excluded.gene_name, protein_matches.gene_name),
                        protein_length=excluded.protein_length,
                        is_hypothetical=excluded.is_hypothetical,
                        identity=excluded.identity,
                        coverage=excluded.coverage,
                        evalue=excluded.evalue,
                        bit_score=excluded.bit_score,
                        domain_hit=excluded.domain_hit,
                        confidence=excluded.confidence,
                        notes=excluded.notes
                    """,
                    (
                        m.project_id,
                        m.analysis_run_id,
                        m.assembly_id,
                        m.protein_id,
                        m.family_id,
                        m.family_name,
                        m.protein_name,
                        m.protein_accession,
                        m.wp_accession,
                        m.gene_name,
                        m.protein_length,
                        is_hyp,
                        m.match_method.value,
                        m.identity,
                        m.coverage,
                        m.evalue,
                        m.bit_score,
                        m.domain_hit,
                        m.confidence.value,
                        m.notes,
                    ),
                )
        return len(matches)

    def list_protein_matches(
        self, project_id: int, assembly_ids: Optional[List[int]] = None
    ) -> List[ProteinMatch]:
        q = "SELECT * FROM protein_matches WHERE project_id=?"
        params: List[Any] = [project_id]
        if assembly_ids:
            placeholders = ",".join("?" for _ in assembly_ids)
            q += f" AND assembly_id IN ({placeholders})"
            params.extend(assembly_ids)
        q += " ORDER BY family_name, assembly_id, confidence"
        with self.connection() as conn:
            rows = conn.execute(q, params).fetchall()
        return [
            ProteinMatch(
                id=r["id"],
                project_id=r["project_id"],
                analysis_run_id=r["analysis_run_id"],
                assembly_id=r["assembly_id"],
                protein_id=r["protein_id"],
                family_id=r["family_id"],
                family_name=r["family_name"],
                protein_name=r["protein_name"],
                protein_accession=r["protein_accession"],
                wp_accession=r["wp_accession"],
                gene_name=r["gene_name"],
                protein_length=r["protein_length"],
                is_hypothetical=bool(r["is_hypothetical"]) if "is_hypothetical" in r.keys() else ("hypothetical" in (r["protein_name"] or "").lower()),
                match_method=MatchMethod(r["match_method"]),
                identity=r["identity"],
                coverage=r["coverage"],
                evalue=r["evalue"],
                bit_score=r["bit_score"],
                domain_hit=r["domain_hit"],
                confidence=MatchConfidence(r["confidence"]),
                notes=r["notes"],
            )
            for r in rows
        ]

    def upsert_download_job(self, job: DownloadJob) -> DownloadJob:
        now = utc_now_iso()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO downloads (
                    project_id, assembly_id, accession, asset_type, category, url,
                    destination_path, relative_path, engine_used, status, total_bytes, downloaded_bytes,
                    checksum_expected, checksum_actual, retries, error_message,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, accession, asset_type) DO UPDATE SET
                    category=excluded.category,
                    url=excluded.url,
                    destination_path=excluded.destination_path,
                    relative_path=COALESCE(excluded.relative_path, downloads.relative_path),
                    engine_used=excluded.engine_used,
                    status=excluded.status,
                    total_bytes=excluded.total_bytes,
                    downloaded_bytes=excluded.downloaded_bytes,
                    checksum_expected=COALESCE(excluded.checksum_expected, downloads.checksum_expected),
                    checksum_actual=COALESCE(excluded.checksum_actual, downloads.checksum_actual),
                    retries=excluded.retries,
                    error_message=excluded.error_message,
                    updated_at=excluded.updated_at
                """,
                (
                    job.project_id,
                    job.assembly_id,
                    job.accession,
                    job.asset_type,
                    job.category,
                    job.url,
                    job.destination_path,
                    job.relative_path,
                    job.engine_used,
                    job.status.value,
                    job.total_bytes,
                    job.downloaded_bytes,
                    job.checksum_expected,
                    job.checksum_actual,
                    job.retries,
                    job.error_message,
                    job.created_at or now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT id FROM downloads WHERE project_id=? AND accession=? AND asset_type=?",
                (job.project_id, job.accession, job.asset_type),
            ).fetchone()
            job.id = row["id"]
        return job

    def update_download_path(self, download_id: int, new_path: str, relative_path: Optional[str] = None) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE downloads SET destination_path=?, relative_path=?, updated_at=? WHERE id=?",
                (new_path, relative_path, utc_now_iso(), download_id),
            )

    def list_downloads(self, project_id: Optional[int] = None, category: Optional[str] = None) -> List[DownloadJob]:
        clauses: List[str] = []
        params: List[Any] = []
        if project_id is not None:
            clauses.append("project_id=?")
            params.append(project_id)
        if category is not None:
            clauses.append("category=?")
            params.append(category)
        q = "SELECT * FROM downloads"
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY updated_at DESC"
        with self.connection() as conn:
            rows = conn.execute(q, params).fetchall()
        return [
            DownloadJob(
                id=r["id"],
                project_id=r["project_id"],
                assembly_id=r["assembly_id"],
                accession=r["accession"],
                asset_type=r["asset_type"],
                category=(r["category"] if "category" in r.keys() and r["category"] else "genome"),
                url=r["url"],
                destination_path=r["destination_path"],
                relative_path=(r["relative_path"] if "relative_path" in r.keys() else None),
                engine_used=r["engine_used"],
                status=DownloadStatus(r["status"]),
                total_bytes=r["total_bytes"],
                downloaded_bytes=r["downloaded_bytes"],
                checksum_expected=r["checksum_expected"],
                checksum_actual=r["checksum_actual"],
                retries=r["retries"],
                error_message=r["error_message"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def add_validation_result(self, vr: ValidationResult) -> ValidationResult:
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO validation_results (
                    project_id, organism_id, assembly_id, user_input, ncbi_organism_name,
                    taxonomy_id, accession, is_match, mismatch_type, details, checked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vr.project_id,
                    vr.organism_id,
                    vr.assembly_id,
                    vr.user_input,
                    vr.ncbi_organism_name,
                    vr.taxonomy_id,
                    vr.accession,
                    int(vr.is_match),
                    vr.mismatch_type,
                    vr.details,
                    vr.checked_at,
                ),
            )
            vr.id = cur.lastrowid
        return vr

    def list_validation_results(self, project_id: int) -> List[ValidationResult]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM validation_results WHERE project_id=? ORDER BY id DESC", (project_id,)
            ).fetchall()
        return [
            ValidationResult(
                id=r["id"],
                project_id=r["project_id"],
                organism_id=r["organism_id"],
                assembly_id=r["assembly_id"],
                user_input=r["user_input"],
                ncbi_organism_name=r["ncbi_organism_name"],
                taxonomy_id=r["taxonomy_id"],
                accession=r["accession"],
                is_match=bool(r["is_match"]),
                mismatch_type=r["mismatch_type"],
                details=r["details"],
                checked_at=r["checked_at"],
            )
            for r in rows
        ]

    def log_error(
        self,
        stage: str,
        message: str,
        project_id: Optional[int] = None,
        entity_ref: str = "",
        error_type: str = "ERROR",
        details: str = "",
    ) -> None:
        now = utc_now_iso()
        explanation, suggestion = diagnose_error(message)
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO errors (project_id, stage, entity_ref, error_type, message, details, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, stage, entity_ref, error_type, message, details, now),
            )
            conn.execute(
                """
                INSERT INTO app_logs (project_id, level, category, message, explanation, suggestion, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, error_type, stage, f"[{entity_ref}] {message}" if entity_ref else message, explanation, suggestion, now),
            )

    def list_errors(self, project_id: Optional[int] = None) -> List[Dict[str, Any]]:
        q = "SELECT * FROM errors"
        params: List[Any] = []
        if project_id is not None:
            q += " WHERE project_id=?"
            params.append(project_id)
        q += " ORDER BY id DESC"
        with self.connection() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def add_app_log(
        self,
        level: str,
        category: str,
        message: str,
        project_id: Optional[int] = None,
        explanation: str = "",
        suggestion: str = "",
        max_entries: int = 2000,
    ) -> LogEntry:
        if level.upper() in ("ERROR", "WARNING") and not explanation:
            explanation, suggestion = diagnose_error(message)
        now = utc_now_iso()
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO app_logs (project_id, level, category, message, explanation, suggestion, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, level.upper(), category, message, explanation, suggestion, now),
            )
            if max_entries > 0:
                conn.execute(
                    "DELETE FROM app_logs WHERE id NOT IN (SELECT id FROM app_logs ORDER BY id DESC LIMIT ?)",
                    (max_entries,),
                )
            return LogEntry(
                id=cur.lastrowid,
                project_id=project_id,
                level=level.upper(),
                category=category,
                message=message,
                explanation=explanation,
                suggestion=suggestion,
                created_at=now,
            )

    def list_app_logs(
        self,
        project_id: Optional[int] = None,
        level: Optional[str] = None,
        limit: int = 500,
    ) -> List[LogEntry]:
        clauses: List[str] = []
        params: List[Any] = []
        if project_id is not None:
            clauses.append("(project_id=? OR project_id IS NULL)")
            params.append(project_id)
        if level and level != "ALL":
            clauses.append("level=?")
            params.append(level.upper())
        q = "SELECT * FROM app_logs"
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self.connection() as conn:
            rows = conn.execute(q, params).fetchall()
        return [
            LogEntry(
                id=r["id"],
                project_id=r["project_id"],
                level=r["level"],
                category=r["category"],
                message=r["message"],
                explanation=r["explanation"],
                suggestion=r["suggestion"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def clear_app_logs(self, project_id: Optional[int] = None) -> None:
        with self.connection() as conn:
            if project_id is not None:
                conn.execute("DELETE FROM app_logs WHERE project_id=?", (project_id,))
            else:
                conn.execute("DELETE FROM app_logs")

    def get_cached_query(self, cache_key: str) -> Optional[Any]:
        now = time.time()
        with self.connection() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM query_cache WHERE cache_key=?", (cache_key,)
            ).fetchone()
            if not row:
                return None
            if float(row["expires_at"]) < now:
                conn.execute("DELETE FROM query_cache WHERE cache_key=?", (cache_key,))
                return None
            return json.loads(row["payload_json"])

    def set_cached_query(self, cache_key: str, payload: Any, ttl_seconds: int = 900) -> None:
        if ttl_seconds <= 0:
            return
        expires = time.time() + ttl_seconds
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO query_cache (cache_key, payload_json, expires_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json=excluded.payload_json,
                    expires_at=excluded.expires_at
                """,
                (cache_key, json.dumps(payload), expires),
            )
            conn.execute("DELETE FROM query_cache WHERE expires_at < ?", (time.time(),))

    def upsert_tool_installation(self, rec: ComponentRecord) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO tool_installations (
                    name, version, platform, architecture, required, download_url,
                    sha256, signature_info, install_path, status, last_checked, backup_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    version=excluded.version,
                    platform=excluded.platform,
                    architecture=excluded.architecture,
                    required=excluded.required,
                    download_url=excluded.download_url,
                    sha256=excluded.sha256,
                    signature_info=excluded.signature_info,
                    install_path=excluded.install_path,
                    status=excluded.status,
                    last_checked=excluded.last_checked,
                    backup_path=excluded.backup_path
                """,
                (
                    rec.name,
                    rec.version,
                    rec.platform,
                    rec.architecture,
                    int(rec.required),
                    rec.download_url,
                    rec.sha256,
                    rec.signature_info,
                    rec.install_path,
                    rec.status.value,
                    rec.last_checked,
                    rec.backup_path,
                ),
            )

    def list_tool_installations(self) -> List[ComponentRecord]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM tool_installations ORDER BY required DESC, name ASC").fetchall()
        return [
            ComponentRecord(
                name=r["name"],
                version=r["version"],
                platform=r["platform"],
                architecture=r["architecture"],
                required=bool(r["required"]),
                download_url=r["download_url"],
                sha256=r["sha256"],
                signature_info=r["signature_info"],
                install_path=r["install_path"],
                status=ComponentStatus(r["status"]),
                last_checked=r["last_checked"],
                backup_path=r["backup_path"],
            )
            for r in rows
        ]

    def get_recovery_summary(self, project_id: Optional[int] = None) -> Dict[str, Any]:
        filter_sql = " WHERE project_id=?" if project_id is not None else ""
        params = [project_id] if project_id is not None else []
        with self.connection() as conn:
            incomplete_downloads = conn.execute(
                f"SELECT COUNT(*) FROM downloads{filter_sql}"
                + (" AND " if filter_sql else " WHERE ")
                + "status IN ('PENDING','DOWNLOADING','PAUSED')",
                params,
            ).fetchone()[0]
            failed_downloads = conn.execute(
                f"SELECT COUNT(*) FROM downloads{filter_sql}"
                + (" AND " if filter_sql else " WHERE ")
                + "status='FAILED'",
                params,
            ).fetchone()[0]
            pending_analyses = conn.execute(
                f"SELECT COUNT(*) FROM assemblies{filter_sql}"
                + (" AND " if filter_sql else " WHERE ")
                + "download_status='COMPLETED' AND analysis_status IN ('PENDING','RUNNING')",
                params,
            ).fetchone()[0]
            completed_assemblies = conn.execute(
                f"SELECT COUNT(*) FROM assemblies{filter_sql}"
                + (" AND " if filter_sql else " WHERE ")
                + "analysis_status='COMPLETED'",
                params,
            ).fetchone()[0]
            failed_analyses = conn.execute(
                f"SELECT COUNT(*) FROM assemblies{filter_sql}"
                + (" AND " if filter_sql else " WHERE ")
                + "analysis_status='FAILED'",
                params,
            ).fetchone()[0]
        return {
            "incomplete_downloads": incomplete_downloads,
            "failed_downloads": failed_downloads,
            "pending_analyses": pending_analyses,
            "completed_assemblies": completed_assemblies,
            "failed_analyses": failed_analyses,
            "has_resumable_work": (incomplete_downloads + pending_analyses + failed_downloads + failed_analyses) > 0,
        }

    def get_dashboard_metrics(self, project_id: Optional[int] = None) -> Dict[str, int]:
        with self.connection() as conn:
            total_projects = conn.execute("SELECT COUNT(*) FROM projects WHERE is_archived=0").fetchone()[0]
            where = " WHERE project_id=?" if project_id is not None else ""
            params = [project_id] if project_id is not None else []

            def scalar(sql: str) -> int:
                return conn.execute(sql, params).fetchone()[0]

            return {
                "total_projects": total_projects,
                "total_organisms": scalar(f"SELECT COUNT(*) FROM organisms{where}"),
                "total_assemblies": scalar(f"SELECT COUNT(*) FROM assemblies{where}"),
                "downloaded_genomes": scalar(
                    f"SELECT COUNT(*) FROM assemblies{where}"
                    + (" AND " if where else " WHERE ")
                    + "download_status='COMPLETED'"
                ),
                "total_proteins": scalar(f"SELECT COUNT(*) FROM proteins{where}"),
                "total_wp_accessions": scalar(f"SELECT COUNT(DISTINCT wp_accession) FROM wp_accessions{where}"),
                "successful_analyses": scalar(
                    f"SELECT COUNT(*) FROM assemblies{where}"
                    + (" AND " if where else " WHERE ")
                    + "analysis_status='COMPLETED'"
                ),
                "failed_analyses": scalar(
                    f"SELECT COUNT(*) FROM assemblies{where}"
                    + (" AND " if where else " WHERE ")
                    + "analysis_status='FAILED'"
                ),
            }

    def get_organism_summary_rows(self, project_id: int) -> List[Dict[str, Any]]:
        sql = """
        SELECT
            a.id AS assembly_id,
            a.db_source,
            a.accessed_at,
            COALESCE(NULLIF(a.organism_name, ''), o.official_name, o.user_input) AS organism,
            COALESCE(a.taxonomy_id, o.taxonomy_id) AS taxonomy_id,
            a.primary_accession AS assembly,
            a.genbank_accession,
            a.refseq_accession,
            a.assembly_level,
            a.genome_size,
            a.download_status,
            a.analysis_status,
            (SELECT COUNT(*) FROM proteins p WHERE p.assembly_id = a.id) AS total_proteins,
            (SELECT COUNT(DISTINCT w.wp_accession) FROM wp_accessions w WHERE w.assembly_id = a.id) AS total_wp_ids
        FROM assemblies a
        JOIN organisms o ON o.id = a.organism_id
        WHERE a.project_id = ?
        ORDER BY organism ASC, a.primary_accession ASC
        """
        with self.connection() as conn:
            rows = conn.execute(sql, (project_id,)).fetchall()
        return [dict(r) for r in rows]
