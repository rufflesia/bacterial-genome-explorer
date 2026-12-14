from __future__ import annotations

import csv
import io
import json
import re
import shutil
import ssl
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import requests

from app.core.task_manager import TaskHandle
from app.infrastructure.downloads.download_manager import DownloadProgress, ResumableDownloader
from app.infrastructure.filesystem.atomic_io import atomic_write_json, atomic_write_text
from app.infrastructure.logging.logger import get_logger
from app.infrastructure.ncbi.base import NCBIDownloadEngine

logger = get_logger("ncbi.api_engine")


def parse_ipg_table(tsv_text: str) -> List[Dict[str, str]]:
    """Parses NCBI Identical Protein Groups (rettype=ipg) TSV into normalized dicts."""
    lines = [ln for ln in tsv_text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return []
    reader = csv.DictReader(io.StringIO("\n".join(lines)), delimiter="\t")
    rows: List[Dict[str, str]] = []
    for raw in reader:
        norm = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        if norm.get("Nucleotide Accession") or norm.get("Assembly"):
            rows.append(norm)
    return rows


def select_best_ipg_locus(
    rows: List[Dict[str, str]],
    preferred_assembly: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    """Picks the best genomic locus from IPG rows:
    1) exact preferred_assembly match, 2) RefSeq with coordinates, 3) any row with coordinates."""
    if not rows:
        return None
    pref = (preferred_assembly or "").strip().upper()
    pref_base = pref.split(".")[0] if pref else ""

    def has_coords(r: Dict[str, str]) -> bool:
        return bool(r.get("Nucleotide Accession") and r.get("Start", "").isdigit() and r.get("Stop", "").isdigit())

    if pref:
        for r in rows:
            asm = r.get("Assembly", "").upper()
            if asm and (asm == pref or asm.split(".")[0] == pref_base) and has_coords(r):
                return r
        for r in rows:
            asm = r.get("Assembly", "").upper()
            if asm and (asm == pref or asm.split(".")[0] == pref_base):
                return r

    for r in rows:
        if r.get("Source", "").lower() == "refseq" and has_coords(r):
            return r
    for r in rows:
        if has_coords(r):
            return r
    return rows[0]


class RateLimiter:
    def __init__(self, calls_per_second: float = 3.0) -> None:
        self._lock = threading.Lock()
        self._min_interval = 1.0 / max(0.5, calls_per_second)
        self._last_ts = 0.0

    def set_rate(self, calls_per_second: float) -> None:
        with self._lock:
            self._min_interval = 1.0 / max(0.5, calls_per_second)

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_ts = time.monotonic()


class NCBIAPIEngine(NCBIDownloadEngine):
    engine_name = "api"
    DATASETS_API_BASE = "https://api.ncbi.nlm.nih.gov/datasets/v2"
    EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

    def __init__(
        self,
        api_key_getter: Callable[[], str],
        email_getter: Callable[[], str],
        timeout: int = 60,
        max_retries: int = 4,
        session: Optional[requests.Session] = None,
    ) -> None:
        self._get_api_key = api_key_getter
        self._get_email = email_getter
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", "BacterialGenomeExplorer/1.2")
        self.downloader = ResumableDownloader(timeout=timeout, max_retries=max_retries, session=self.session)
        self.rate_limiter = RateLimiter(3.0)
        self._use_system_ssl = False

    def is_available(self) -> bool:
        return True

    def _headers(self, accept: str = "application/json") -> Dict[str, str]:
        h = {"Accept": accept, "User-Agent": "BacterialGenomeExplorer/1.2"}
        key = self._get_api_key()
        if key:
            h["api-key"] = key
            self.rate_limiter.set_rate(9.0)
        else:
            self.rate_limiter.set_rate(2.8)
        return h

    def _get_text_urllib(self, url: str, params: Optional[dict] = None, accept: str = "text/plain") -> str:
        full_url = url
        if params:
            qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            full_url = f"{url}?{qs}"
        ctx = ssl.create_default_context()
        req = urllib.request.Request(full_url, headers=self._headers(accept))
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _get_text(self, url: str, params: Optional[dict] = None, accept: str = "text/plain") -> str:
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            self.rate_limiter.acquire()
            try:
                if self._use_system_ssl:
                    return self._get_text_urllib(url, params, accept=accept)
                try:
                    resp = self.session.get(
                        url,
                        params=params,
                        headers=self._headers(accept),
                        timeout=(min(15, self.timeout), self.timeout),
                    )
                    if resp.status_code == 429:
                        time.sleep(min(10.0, float(2 ** attempt)))
                        continue
                    resp.raise_for_status()
                    return resp.text
                except requests.exceptions.SSLError as ssl_exc:
                    logger.warning("SSL error on NCBI request (%s); using native OS trust store.", ssl_exc)
                    self._use_system_ssl = True
                    return self._get_text_urllib(url, params, accept=accept)
            except Exception as exc:
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(min(12.0, float(2 ** attempt)))
        raise RuntimeError(f"NCBI API request failed for {url}: {last_err}")

    def _get_json(self, url: str, params: Optional[dict] = None) -> Dict[str, Any]:
        raw = self._get_text(url, params=params, accept="application/json")
        return json.loads(raw)

    def _rank_candidates(self, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        level_rank = {"Complete Genome": 0, "Chromosome": 1, "Scaffold": 2, "Contig": 3}

        def key_fn(rec: Dict[str, Any]):
            acc = rec.get("primary_accession") or ""
            has_refseq = 0 if (acc.startswith("GCF_") or rec.get("refseq_accession")) else 1
            is_primary_refseq = 0 if acc.startswith("GCF_") else 1
            lvl = level_rank.get(rec.get("assembly_level") or "", 4)
            return (has_refseq, is_primary_refseq, lvl)

        return sorted(records, key=key_fn)

    def search_assemblies(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        q = query.strip()
        if q.upper().startswith(("GCA_", "GCF_")):
            url = f"{self.DATASETS_API_BASE}/genome/accession/{q}/dataset_report"
            data = self._get_json(url)
            return self._parse_dataset_reports(data)

        try:
            url = f"{self.DATASETS_API_BASE}/genome/taxon/{requests.utils.quote(q)}/dataset_report"
            data = self._get_json(url, params={"page_size": limit})
            reports = self._parse_dataset_reports(data)
            if reports:
                return self._rank_candidates(reports)
        except Exception as exc:
            logger.warning("Datasets v2 taxon search failed for %s (%s), trying E-utilities", q, exc)

        return self._rank_candidates(self._search_assemblies_eutils(q, limit=limit))

    def _search_assemblies_eutils(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {
            "db": "assembly",
            "term": f"{query}[Organism]" if not query.upper().startswith(("GCA_", "GCF_")) else query,
            "retmode": "json", "retmax": limit, "email": self._get_email(),
        }
        key = self._get_api_key()
        if key:
            params["api_key"] = key
        search_res = self._get_json(f"{self.EUTILS_BASE}/esearch.fcgi", params=params)
        id_list = search_res.get("esearchresult", {}).get("idlist", [])
        if not id_list:
            return []
        sum_params = {"db": "assembly", "id": ",".join(id_list), "retmode": "json", "email": self._get_email()}
        if key:
            sum_params["api_key"] = key
        summary = self._get_json(f"{self.EUTILS_BASE}/esummary.fcgi", params=sum_params)
        result_block = summary.get("result", {})
        records: List[Dict[str, Any]] = []
        for uid in id_list:
            item = result_block.get(uid)
            if not isinstance(item, dict):
                continue
            acc = item.get("assemblyaccession", "")
            syn = item.get("synonym", {}) or {}
            records.append(
                {
                    "primary_accession": acc,
                    "genbank_accession": syn.get("genbank") or (acc if acc.startswith("GCA_") else None),
                    "refseq_accession": syn.get("refseq") or (acc if acc.startswith("GCF_") else None),
                    "organism_name": item.get("organism", ""),
                    "taxonomy_id": int(item["taxid"]) if str(item.get("taxid", "")).isdigit() else None,
                    "assembly_level": item.get("assemblystatus", ""),
                    "assembly_status": item.get("refseq_category", "current"),
                    "genome_size": int(item.get("meta_total_length", 0) or 0) or None,
                    "submitter": item.get("submitterorganization", ""),
                    "release_date": item.get("seqreleasedate", ""),
                    "raw": item,
                }
            )
        return records

    def _parse_dataset_reports(self, data: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for rep in data.get("reports", []):
            acc = rep.get("accession", "")
            paired = rep.get("paired_accession")
            org = rep.get("organism", {}) or {}
            asm_info = rep.get("assembly_info", {}) or {}
            stats = rep.get("assembly_stats", {}) or {}
            genbank = acc if acc.startswith("GCA_") else (paired if paired and paired.startswith("GCA_") else None)
            refseq = acc if acc.startswith("GCF_") else (paired if paired and paired.startswith("GCF_") else None)
            total_len = stats.get("total_sequence_length")
            out.append(
                {
                    "primary_accession": acc,
                    "genbank_accession": genbank,
                    "refseq_accession": refseq,
                    "organism_name": org.get("organism_name", ""),
                    "taxonomy_id": org.get("tax_id"),
                    "strain": (org.get("infraspecific_names") or {}).get("strain"),
                    "assembly_level": asm_info.get("assembly_level"),
                    "assembly_status": asm_info.get("assembly_status"),
                    "genome_size": int(total_len) if str(total_len).isdigit() else None,
                    "submitter": asm_info.get("submitter"),
                    "release_date": asm_info.get("release_date"),
                    "raw": rep,
                }
            )
        return out

    def download_metadata(self, accession: str, dest_dir: Optional[Path] = None) -> Dict[str, Any]:
        url = f"{self.DATASETS_API_BASE}/genome/accession/{accession}/dataset_report"
        data = self._get_json(url)
        if dest_dir:
            dest_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(dest_dir / f"{accession}_metadata.json", data)
        return data

    def _download_datasets_zip(
        self, accession: str, include_annotation_types: List[str], dest_dir: Path,
        zip_name: str, task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Dict[str, Path]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        params = "&".join(f"include_annotation_type={t}" for t in include_annotation_types)
        url = f"{self.DATASETS_API_BASE}/genome/accession/{accession}/download?{params}"
        zip_path = dest_dir / zip_name
        self.downloader.download_file(
            url=url, destination=zip_path, task_handle=task_handle,
            on_progress=on_progress, headers=self._headers(accept="application/zip"),
        )
        extracted: Dict[str, Path] = {}
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                if member.endswith("/") or ".." in member:
                    continue
                fname = Path(member).name
                out_path = dest_dir / fname
                with zf.open(member) as src, open(out_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                lower = fname.lower()
                if lower.endswith("protein.faa") or lower.endswith(".faa"):
                    extracted["protein_fasta"] = out_path
                elif "cds" in lower and lower.endswith(".fna"):
                    extracted["cds_fasta"] = out_path
                elif "rna" in lower and lower.endswith(".fna"):
                    extracted["rna_fasta"] = out_path
                elif lower.endswith(".fna"):
                    extracted["genomic_fasta"] = out_path
                elif lower.endswith(".gff") or lower.endswith(".gff3"):
                    extracted["gff3"] = out_path
                elif lower.endswith(".gbff"):
                    extracted["gbff"] = out_path
                elif lower.endswith(".jsonl") or lower.endswith("report.json"):
                    extracted["metadata"] = out_path
        return extracted

    def download_assembly(
        self, accession: str, dest_dir: Path, include_rna: bool = True,
        include_gff3: bool = True, include_gbff: bool = True,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Dict[str, Path]:
        types = ["GENOME_FASTA", "PROT_FASTA", "CDS_FASTA"]
        if include_rna:
            types.append("RNA_FASTA")
        if include_gff3:
            types.append("GENOME_GFF")
        if include_gbff:
            types.append("GENOME_GBFF")
        files = self._download_datasets_zip(
            accession, types, dest_dir, f"{accession}_api_package.zip", task_handle, on_progress
        )
        self.download_metadata(accession, dest_dir)
        return files

    def download_proteins(
        self, accession: str, dest_dir: Path,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Path:
        files = self._download_datasets_zip(
            accession, ["PROT_FASTA"], dest_dir, f"{accession}_prot.zip", task_handle, on_progress
        )
        if "protein_fasta" not in files:
            raise FileNotFoundError(f"Protein FASTA (protein.faa) is not available on NCBI for {accession}")
        return files["protein_fasta"]

    def download_cds(
        self, accession: str, dest_dir: Path,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Path:
        files = self._download_datasets_zip(
            accession, ["CDS_FASTA"], dest_dir, f"{accession}_cds.zip", task_handle, on_progress
        )
        if "cds_fasta" not in files:
            raise FileNotFoundError(f"CDS FASTA not available via API for {accession}")
        return files["cds_fasta"]

    def download_wp_protein_and_gene(
        self,
        protein_accession: str,
        dest_dir: Path,
        preferred_assembly: Optional[str] = None,
        include_full_genome: bool = False,
        task_handle: Optional[TaskHandle] = None,
    ) -> Dict[str, Any]:
        """Fetches exact protein FASTA (.faa), NCBI IPG locus table (.tsv), exact coding DNA
        sequence (.fna) from nuccore, and optionally the full genome assembly for a WP_ accession."""
        acc = protein_accession.strip()
        if not acc or not re.match(r"^[A-Za-z0-9_.]+$", acc):
            raise ValueError(f"Invalid protein / WP_ accession: '{protein_accession}'")

        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        key = self._get_api_key()
        base_params: Dict[str, Any] = {"email": self._get_email()}
        if key:
            base_params["api_key"] = key

        result: Dict[str, Any] = {
            "accession": acc,
            "destination_dir": str(dest_dir),
            "files": {},
            "locus": None,
            "resolved_assembly": preferred_assembly,
        }

        # 1. Protein amino acid FASTA
        prot_fasta = self._get_text(
            f"{self.EUTILS_BASE}/efetch.fcgi",
            params={**base_params, "db": "protein", "id": acc, "rettype": "fasta", "retmode": "text"},
        )
        if not prot_fasta.lstrip().startswith(">"):
            raise RuntimeError(f"NCBI did not return valid protein FASTA for {acc}")
        prot_path = dest_dir / f"{acc}_protein.faa"
        atomic_write_text(prot_path, prot_fasta)
        result["files"]["protein_fasta"] = str(prot_path)

        # 2. Identical Protein Groups (IPG) lookup to resolve exact genomic coordinates & RefSeq assembly
        locus: Optional[Dict[str, str]] = None
        try:
            ipg_text = self._get_text(
                f"{self.EUTILS_BASE}/efetch.fcgi",
                params={**base_params, "db": "protein", "id": acc, "rettype": "ipg", "retmode": "text"},
            )
            if ipg_text.strip():
                ipg_path = dest_dir / f"{acc}_ipg.tsv"
                atomic_write_text(ipg_path, ipg_text)
                result["files"]["ipg_tsv"] = str(ipg_path)
                rows = parse_ipg_table(ipg_text)
                locus = select_best_ipg_locus(rows, preferred_assembly=preferred_assembly)
                result["locus"] = locus
                if locus and locus.get("Assembly"):
                    result["resolved_assembly"] = locus["Assembly"]
        except Exception as exc:
            logger.warning("IPG lookup failed for %s: %s", acc, exc)

        # 3. Exact coding gene / genomic DNA locus FASTA from nuccore
        if locus and locus.get("Nucleotide Accession") and locus.get("Start", "").isdigit() and locus.get("Stop", "").isdigit():
            nuc_acc = locus["Nucleotide Accession"]
            strand_num = "2" if locus.get("Strand", "+") == "-" else "1"
            dna_fasta = self._get_text(
                f"{self.EUTILS_BASE}/efetch.fcgi",
                params={
                    **base_params,
                    "db": "nuccore",
                    "id": nuc_acc,
                    "seq_start": locus["Start"],
                    "seq_stop": locus["Stop"],
                    "strand": strand_num,
                    "rettype": "fasta",
                    "retmode": "text",
                },
            )
            if dna_fasta.lstrip().startswith(">"):
                dna_path = dest_dir / f"{acc}_coding_dna.fna"
                atomic_write_text(dna_path, dna_fasta)
                result["files"]["coding_dna_fasta"] = str(dna_path)

        # 4. Optional complete genome assembly download via NCBI Datasets API
        resolved_asm = result.get("resolved_assembly")
        if include_full_genome and resolved_asm:
            genome_dir = dest_dir / f"genome_{resolved_asm}"
            genome_files = self.download_assembly(resolved_asm, genome_dir, task_handle=task_handle)
            result["files"]["genome_dir"] = str(genome_dir)
            for k, p in genome_files.items():
                result["files"][f"genome_{k}"] = str(p)

        summary_path = dest_dir / f"{acc}_summary.json"
        atomic_write_json(summary_path, result)
        result["files"]["summary_json"] = str(summary_path)
        return result
