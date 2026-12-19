from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DownloadEngineMode(str, Enum):
    AUTOMATIC = "automatic"
    CLI = "cli"
    API = "api"


class DownloadStatus(str, Enum):
    PENDING = "PENDING"
    DOWNLOADING = "DOWNLOADING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class AnalysisStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"


class MatchMethod(str, Enum):
    ANNOTATION = "ANNOTATION"
    BLASTP = "BLASTP"
    HMMER = "HMMER"
    COMBINED = "COMBINED"


class MatchConfidence(str, Enum):
    CONFIRMED = "CONFIRMED"
    HIGH_CONFIDENCE = "HIGH_CONFIDENCE"
    POSSIBLE = "POSSIBLE"
    ANNOTATION_ONLY = "ANNOTATION_ONLY"
    NO_MATCH = "NO_MATCH"
    ANALYSIS_FAILED = "ANALYSIS_FAILED"


class ComponentStatus(str, Enum):
    NOT_INSTALLED = "NOT_INSTALLED"
    INSTALLED = "INSTALLED"
    VERIFIED = "VERIFIED"
    CORRUPTED = "CORRUPTED"
    OUTDATED = "OUTDATED"
    FAILED = "FAILED"


class Project(BaseModel):
    id: Optional[int] = None
    name: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    creator: str = ""
    export_version: int = 1
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    search_params: Dict[str, Any] = Field(default_factory=dict)
    is_archived: bool = False


class Organism(BaseModel):
    id: Optional[int] = None
    project_id: int
    user_input: str
    official_name: Optional[str] = None
    taxonomy_id: Optional[int] = None
    strain: Optional[str] = None
    synonyms: List[str] = Field(default_factory=list)
    validation_status: str = "PENDING"
    created_at: str = Field(default_factory=utc_now_iso)


class Assembly(BaseModel):
    id: Optional[int] = None
    project_id: int
    organism_id: int
    db_source: str = "RefSeq"
    genbank_accession: Optional[str] = None
    refseq_accession: Optional[str] = None
    primary_accession: str
    organism_name: str = ""
    taxonomy_id: Optional[int] = None
    assembly_level: Optional[str] = None
    assembly_status: Optional[str] = None
    genome_size: Optional[int] = None
    submitter: Optional[str] = None
    release_date: Optional[str] = None
    accessed_at: str = Field(default_factory=utc_now_iso)
    download_status: DownloadStatus = DownloadStatus.PENDING
    analysis_status: AnalysisStatus = AnalysisStatus.PENDING
    local_dir: Optional[str] = None
    metadata_json: Dict[str, Any] = Field(default_factory=dict)


class Protein(BaseModel):
    id: Optional[int] = None
    project_id: int
    assembly_id: int
    protein_accession: str
    wp_accession: Optional[str] = None
    protein_name: str = ""
    description: str = ""
    gene_name: Optional[str] = None
    locus_tag: Optional[str] = None
    length: int = 0
    is_hypothetical: bool = False
    sequence_file: Optional[str] = None
    sequence: Optional[str] = None
    organism_name: str = ""
    assembly_accession: str = ""


class ProteinFamily(BaseModel):
    id: Optional[int] = None
    project_id: int
    name: str = Field(..., min_length=1)
    synonyms: List[str] = Field(default_factory=list)
    description: str = ""
    reference_fasta: Optional[str] = None
    hmm_profile_path: Optional[str] = None
    evalue_threshold: float = 1e-5
    identity_threshold: float = 40.0
    coverage_threshold: float = 60.0


class ProteinMatch(BaseModel):
    id: Optional[int] = None
    project_id: int
    analysis_run_id: Optional[int] = None
    assembly_id: int
    protein_id: Optional[int] = None
    family_id: int
    family_name: str
    protein_name: str = ""
    protein_accession: str = ""
    wp_accession: Optional[str] = None
    gene_name: Optional[str] = None
    protein_length: int = 0
    is_hypothetical: bool = False
    match_method: MatchMethod = MatchMethod.ANNOTATION
    identity: Optional[float] = None
    coverage: Optional[float] = None
    evalue: Optional[float] = None
    bit_score: Optional[float] = None
    domain_hit: Optional[str] = None
    confidence: MatchConfidence = MatchConfidence.NO_MATCH
    notes: str = ""


class AnalysisRun(BaseModel):
    id: Optional[int] = None
    project_id: int
    status: AnalysisStatus = AnalysisStatus.PENDING
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: Optional[str] = None
    methods_enabled: List[str] = Field(default_factory=lambda: ["ANNOTATION"])
    parameters: Dict[str, Any] = Field(default_factory=dict)
    total_assemblies: int = 0
    completed_assemblies: int = 0
    failed_assemblies: int = 0
    error_message: Optional[str] = None


class DownloadJob(BaseModel):
    id: Optional[int] = None
    project_id: int
    assembly_id: Optional[int] = None
    accession: str
    asset_type: str
    category: str = "genome"
    url: str = ""
    destination_path: str = ""
    relative_path: Optional[str] = None
    engine_used: str = "api"
    status: DownloadStatus = DownloadStatus.PENDING
    total_bytes: int = 0
    downloaded_bytes: int = 0
    checksum_expected: Optional[str] = None
    checksum_actual: Optional[str] = None
    retries: int = 0
    error_message: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class ValidationResult(BaseModel):
    id: Optional[int] = None
    project_id: int
    organism_id: Optional[int] = None
    assembly_id: Optional[int] = None
    user_input: str
    ncbi_organism_name: Optional[str] = None
    taxonomy_id: Optional[int] = None
    accession: Optional[str] = None
    is_match: bool = True
    mismatch_type: Optional[str] = None
    details: str = ""
    checked_at: str = Field(default_factory=utc_now_iso)


class ComponentRecord(BaseModel):
    name: str
    version: str
    platform: str
    architecture: str
    required: bool = False
    download_url: str = ""
    sha256: Optional[str] = None
    signature_info: Optional[str] = None
    install_path: Optional[str] = None
    status: ComponentStatus = ComponentStatus.NOT_INSTALLED
    last_checked: str = Field(default_factory=utc_now_iso)
    backup_path: Optional[str] = None


class LogEntry(BaseModel):
    id: Optional[int] = None
    project_id: Optional[int] = None
    level: str = "INFO"
    category: str = "general"
    message: str
    explanation: str = ""
    suggestion: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
