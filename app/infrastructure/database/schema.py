SCHEMA_VERSION = 2

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT DEFAULT '',
    creator TEXT DEFAULT '',
    export_version INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    search_params_json TEXT DEFAULT '{}',
    is_archived INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS organisms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_input TEXT NOT NULL,
    official_name TEXT,
    taxonomy_id INTEGER,
    strain TEXT,
    synonyms_json TEXT DEFAULT '[]',
    validation_status TEXT DEFAULT 'PENDING',
    created_at TEXT NOT NULL,
    UNIQUE(project_id, user_input)
);

CREATE TABLE IF NOT EXISTS assemblies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    organism_id INTEGER NOT NULL REFERENCES organisms(id) ON DELETE CASCADE,
    db_source TEXT DEFAULT 'RefSeq',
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
    accessed_at TEXT DEFAULT '',
    download_status TEXT DEFAULT 'PENDING',
    analysis_status TEXT DEFAULT 'PENDING',
    local_dir TEXT,
    metadata_json TEXT DEFAULT '{}',
    UNIQUE(project_id, primary_accession)
);

CREATE TABLE IF NOT EXISTS proteins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    assembly_id INTEGER NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    protein_accession TEXT NOT NULL,
    wp_accession TEXT,
    protein_name TEXT DEFAULT '',
    description TEXT DEFAULT '',
    gene_name TEXT,
    locus_tag TEXT,
    length INTEGER DEFAULT 0,
    is_hypothetical INTEGER DEFAULT 0,
    sequence_file TEXT,
    organism_name TEXT DEFAULT '',
    assembly_accession TEXT DEFAULT '',
    UNIQUE(project_id, assembly_id, protein_accession)
);

CREATE TABLE IF NOT EXISTS wp_accessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    assembly_id INTEGER NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    protein_id INTEGER REFERENCES proteins(id) ON DELETE CASCADE,
    wp_accession TEXT NOT NULL,
    protein_name TEXT DEFAULT '',
    gene_name TEXT,
    organism_name TEXT DEFAULT '',
    assembly_accession TEXT DEFAULT '',
    UNIQUE(project_id, assembly_id, wp_accession)
);

CREATE TABLE IF NOT EXISTS protein_families (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    synonyms_json TEXT DEFAULT '[]',
    description TEXT DEFAULT '',
    reference_fasta TEXT,
    hmm_profile_path TEXT,
    evalue_threshold REAL DEFAULT 1e-5,
    identity_threshold REAL DEFAULT 40.0,
    coverage_threshold REAL DEFAULT 60.0,
    UNIQUE(project_id, name)
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    methods_json TEXT DEFAULT '[]',
    parameters_json TEXT DEFAULT '{}',
    total_assemblies INTEGER DEFAULT 0,
    completed_assemblies INTEGER DEFAULT 0,
    failed_assemblies INTEGER DEFAULT 0,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS protein_matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    analysis_run_id INTEGER REFERENCES analysis_runs(id) ON DELETE SET NULL,
    assembly_id INTEGER NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    protein_id INTEGER REFERENCES proteins(id) ON DELETE CASCADE,
    family_id INTEGER NOT NULL REFERENCES protein_families(id) ON DELETE CASCADE,
    family_name TEXT NOT NULL,
    protein_name TEXT DEFAULT '',
    protein_accession TEXT DEFAULT '',
    wp_accession TEXT,
    gene_name TEXT,
    protein_length INTEGER DEFAULT 0,
    is_hypothetical INTEGER DEFAULT 0,
    match_method TEXT NOT NULL,
    identity REAL,
    coverage REAL,
    evalue REAL,
    bit_score REAL,
    domain_hit TEXT,
    confidence TEXT NOT NULL,
    notes TEXT DEFAULT '',
    UNIQUE(project_id, assembly_id, family_id, protein_accession, match_method)
);

CREATE TABLE IF NOT EXISTS downloads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    assembly_id INTEGER REFERENCES assemblies(id) ON DELETE CASCADE,
    accession TEXT NOT NULL,
    asset_type TEXT NOT NULL,
    category TEXT DEFAULT 'genome',
    url TEXT DEFAULT '',
    destination_path TEXT DEFAULT '',
    relative_path TEXT,
    engine_used TEXT DEFAULT 'api',
    status TEXT NOT NULL,
    total_bytes INTEGER DEFAULT 0,
    downloaded_bytes INTEGER DEFAULT 0,
    checksum_expected TEXT,
    checksum_actual TEXT,
    retries INTEGER DEFAULT 0,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, accession, asset_type)
);

CREATE TABLE IF NOT EXISTS validation_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    organism_id INTEGER REFERENCES organisms(id) ON DELETE CASCADE,
    assembly_id INTEGER REFERENCES assemblies(id) ON DELETE CASCADE,
    user_input TEXT NOT NULL,
    ncbi_organism_name TEXT,
    taxonomy_id INTEGER,
    accession TEXT,
    is_match INTEGER DEFAULT 1,
    mismatch_type TEXT,
    details TEXT DEFAULT '',
    checked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,
    entity_ref TEXT DEFAULT '',
    error_type TEXT DEFAULT 'ERROR',
    message TEXT NOT NULL,
    details TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    level TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    explanation TEXT DEFAULT '',
    suggestion TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS query_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_installations (
    name TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    platform TEXT NOT NULL,
    architecture TEXT NOT NULL,
    required INTEGER DEFAULT 0,
    download_url TEXT DEFAULT '',
    sha256 TEXT,
    signature_info TEXT,
    install_path TEXT,
    status TEXT NOT NULL,
    last_checked TEXT NOT NULL,
    backup_path TEXT
);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_assemblies_db ON assemblies(project_id, db_source);
CREATE INDEX IF NOT EXISTS idx_proteins_assembly ON proteins(project_id, assembly_id);
CREATE INDEX IF NOT EXISTS idx_proteins_wp ON proteins(project_id, wp_accession);
CREATE INDEX IF NOT EXISTS idx_matches_proj_asm ON protein_matches(project_id, assembly_id);
CREATE INDEX IF NOT EXISTS idx_matches_family ON protein_matches(project_id, family_id);
CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(project_id, status);
CREATE INDEX IF NOT EXISTS idx_app_logs_created ON app_logs(id DESC);
"""
