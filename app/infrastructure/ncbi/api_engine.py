from __future__ import annotations

import csv
import hashlib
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
        max_retries: int = 3,
        session: Optional[requests.Session] = None,
        cache_getter: Optional[Callable[[str], Optional[Any]]] = None,
        cache_setter: Optional[Callable[[str, Any, int], None]] = None,
        cache_ttl_seconds: int = 900,
    ) -> None:
        self._get_api_key = api_key_getter
        self._get_email = email_getter
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", "BacterialGenomeExplorer/2.0")
        self.downloader = ResumableDownloader(timeout=timeout, max_retries=max_retries, session=self.session)
        self.rate_limiter = RateLimiter(3.0)
        self._use_system_ssl = False
        self._cache_get = cache_getter
        self._cache_set = cache_setter
        self._cache_ttl = cache_ttl_seconds

    def is_available(self) -> bool:
        return True

    def _headers(self, accept: str = "application/json", content_type: Optional[str] = None) -> Dict[str, str]:
        h = {"Accept": accept, "User-Agent": "BacterialGenomeExplorer/2.0"}
        if content_type:
            h["Content-Type"] = content_type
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
            qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
            full_url = f"{url}?{qs}"
        ctx = ssl.create_default_context()
        req = urllib.request.Request(full_url, headers=self._headers(accept))
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _post_json_urllib(self, url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        ctx = ssl.create_default_context()
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers=self._headers("application/json", "application/json"), method="POST"
        )
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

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
        return json.loads(raw) if raw.strip() else {}

    def _post_json(self, url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            self.rate_limiter.acquire()
            try:
                if self._use_system_ssl:
                    return self._post_json_urllib(url, payload)
                try:
                    resp = self.session.post(
                        url,
                        json=payload,
                        headers=self._headers("application/json", "application/json"),
                        timeout=(min(15, self.timeout), self.timeout),
                    )
                    if resp.status_code == 429:
                        time.sleep(min(10.0, float(2 ** attempt)))
                        continue
                    resp.raise_for_status()
                    return resp.json() if resp.text.strip() else {}
                except requests.exceptions.SSLError:
                    self._use_system_ssl = True
                    return self._post_json_urllib(url, payload)
            except Exception as exc:
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(min(12.0, float(2 ** attempt)))
        raise RuntimeError(f"NCBI API POST failed for {url}: {last_err}")

    def _cache_key(self, prefix: str, payload: Any) -> str:
        raw = json.dumps({"p": prefix, "d": payload}, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _rank_candidates(self, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        level_rank = {"Complete Genome": 0, "Chromosome": 1, "Scaffold": 2, "Contig": 3}

        def key_fn(rec: Dict[str, Any]):
            acc = rec.get("primary_accession") or ""
            has_refseq = 0 if (acc.startswith("GCF_") or rec.get("refseq_accession")) else 1
            is_primary_refseq = 0 if acc.startswith("GCF_") else 1
            lvl = level_rank.get(rec.get("assembly_level") or "", 4)
            return (has_refseq, is_primary_refseq, lvl)

        return sorted(records, key=key_fn)

    def _build_filter_params(
        self,
        limit: int = 25,
        assembly_source: Optional[str] = None,
        assembly_level: Optional[str] = None,
        reference_only: bool = False,
        annotated_only: bool = False,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "page_size": max(1, min(1000, limit)),
            "filters.exclude_paired_reports": "true",
        }
        if assembly_source and assembly_source.lower() in ("refseq", "genbank"):
            params["filters.assembly_source"] = assembly_source.lower()
        if assembly_level:
            lvl = "complete_genome" if assembly_level.lower() == "complete" else assembly_level.lower()
            params["filters.assembly_level"] = lvl
        if reference_only:
            params["filters.reference_only"] = "true"
        if annotated_only:
            params["filters.has_annotation"] = "true"
        return params

    def search_assemblies(
        self,
        query: str,
        limit: int = 25,
        assembly_source: Optional[str] = None,
        assembly_level: Optional[str] = None,
        reference_only: bool = False,
        annotated_only: bool = False,
    ) -> List[Dict[str, Any]]:
        q = query.strip()
        if not q:
            return []

        ckey = self._cache_key(
            "search_assemblies",
            [q, limit, assembly_source, assembly_level, reference_only, annotated_only],
        )
        if self._cache_get:
            cached = self._cache_get(ckey)
            if cached is not None:
                return cached

        params = self._build_filter_params(
            limit=limit,
            assembly_source=assembly_source,
            assembly_level=assembly_level,
            reference_only=reference_only,
            annotated_only=annotated_only,
        )

        reports: List[Dict[str, Any]] = []
        upper = q.upper()
        if upper.startswith(("GCA_", "GCF_")):
            url = f"{self.DATASETS_API_BASE}/genome/accession/{q}/dataset_report"
            data = self._get_json(url)
            reports = self._parse_dataset_reports(data)
        elif upper.startswith(("PRJNA", "PRJEB", "PRJDB")):
            url = f"{self.DATASETS_API_BASE}/genome/bioproject/{q}/dataset_report"
            data = self._get_json(url, params=params)
            reports = self._parse_dataset_reports(data)
        elif upper.startswith(("SAMN", "SAMEA", "SAMD")):
            url = f"{self.DATASETS_API_BASE}/genome/biosample/{q}/dataset_report"
            data = self._get_json(url, params=params)
            reports = self._parse_dataset_reports(data)
        else:
            try:
                url = f"{self.DATASETS_API_BASE}/genome/taxon/{requests.utils.quote(q)}/dataset_report"
                data = self._get_json(url, params=params)
                reports = self._parse_dataset_reports(data)
            except Exception as exc:
                logger.warning("Datasets v2 taxon search failed for %s (%s), trying E-utilities", q, exc)
            if not reports:
                reports = self._search_assemblies_eutils(q, limit=limit, assembly_source=assembly_source)

        ranked = self._rank_candidates(reports)
        if self._cache_set and ranked:
            self._cache_set(ckey, ranked, self._cache_ttl)
        return ranked

    def search_assemblies_batch(self, accessions: List[str]) -> List[Dict[str, Any]]:
        """Uses NCBI Datasets v2 POST /genome/dataset_report in chunks of 50."""
        cleaned = [a.strip() for a in accessions if a and a.strip()]
        if not cleaned:
            return []
        all_reports: List[Dict[str, Any]] = []
        url = f"{self.DATASETS_API_BASE}/genome/dataset_report"
        for i in range(0, len(cleaned), 50):
            chunk = cleaned[i:i + 50]
            data = self._post_json(url, {"accessions": chunk})
            all_reports.extend(self._parse_dataset_reports(data))
        return self._rank_candidates(all_reports)

    def get_download_summary(self, accession: str) -> Dict[str, Any]:
        """Pre-download check via GET /genome/accession/{acc}/download_summary."""
        url = f"{self.DATASETS_API_BASE}/genome/accession/{accession}/download_summary"
        data = self._get_json(url)
        hydrated = data.get("hydrated", {}) or {}
        avail = data.get("available_files", {}) or {}
        return {
            "accession": accession,
            "estimated_mb": hydrated.get("estimated_file_size_mb", 0),
            "has_protein_fasta": bool((avail.get("prot_fasta") or {}).get("file_count", 0)),
            "has_genome_fasta": bool((avail.get("all_genomic_fasta") or {}).get("file_count", 0)),
            "has_gff3": bool((avail.get("genome_gff") or {}).get("file_count", 0)),
            "has_gbff": bool((avail.get("genome_gbff") or {}).get("file_count", 0)),
            "raw": data,
        }

    def get_annotation_report(self, accession: str, search_text: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        """Lightweight pre-download gene/protein preview via /annotation_report."""
        url = f"{self.DATASETS_API_BASE}/genome/accession/{accession}/annotation_report"
        params: Dict[str, Any] = {"page_size": max(1, min(1000, limit))}
        if search_text and search_text.strip():
            params["search_text"] = search_text.strip()
        data = self._get_json(url, params=params)
        rows: List[Dict[str, Any]] = []
        for rep in data.get("reports", []):
            ann = rep.get("annotation", {}) or {}
            prots = ann.get("proteins", []) or []
            wp = prots[0].get("accession_version", "") if prots else ""
            rows.append({
                "gene_id": ann.get("gene_id", ""),
                "symbol": ann.get("symbol", ""),
                "locus_tag": ann.get("locus_tag", ""),
                "name": ann.get("name", ""),
                "wp_accession": wp,
                "gene_type": ann.get("gene_type", ""),
            })
        return rows

    def search_proteins_remote(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        """Searches NCBI Protein database directly (by WP_ accession or protein/gene name)."""
        q = query.strip()
        if not q:
            return []
        key = self._get_api_key()
        base = {"db": "protein", "retmode": "json", "email": self._get_email()}
        if key:
            base["api_key"] = key

        term = f"{q}[Accession]" if re.match(r"^(?:WP|NP|YP|XP|AP)_\d+", q, re.IGNORECASE) else f"({q}) AND bacteria[Organism]"
        es = self._get_json(f"{self.EUTILS_BASE}/esearch.fcgi", params={**base, "term": term, "retmax": limit})
        ids = es.get("esearchresult", {}).get("idlist", [])
        if not ids:
            return []
        sm = self._get_json(f"{self.EUTILS_BASE}/esummary.fcgi", params={**base, "id": ",".join(ids)})
        res_block = sm.get("result", {})
        out: List[Dict[str, Any]] = []
        for uid in ids:
            item = res_block.get(uid)
            if not isinstance(item, dict):
                continue
            acc = item.get("accessionversion") or item.get("caption") or ""
            title = item.get("title") or ""
            out.append({
                "protein_accession": acc,
                "wp_accession": acc if acc.startswith("WP_") else "",
                "protein_name": title,
                "organism_name": item.get("organism") or "",
                "length": int(item.get("slen") or 0),
                "taxid": item.get("taxid"),
                "is_hypothetical": "hypothetical" in title.lower(),
            })
        return out

    def _search_assemblies_eutils(
        self, query: str, limit: int = 25, assembly_source: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        term = f"{query}[Organism]" if not query.upper().startswith(("GCA_", "GCF_")) else query
        if assembly_source and assembly_source.lower() == "refseq":
            term += " AND latest_refseq[filter]"
        params: Dict[str, Any] = {
            "db": "assembly", "term": term, "retmode": "json", "retmax": limit, "email": self._get_email(),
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
                    "db_source": "RefSeq" if acc.startswith("GCF_") else "GenBank",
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
                    "db_source": "RefSeq" if acc.startswith("GCF_") else "GenBank",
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
                elif lower == "sequence_report.jsonl":
                    extracted["seq_report"] = out_path
                elif lower.endswith(".jsonl") or lower.endswith("report.json"):
                    extracted["metadata"] = out_path
        return extracted

    def download_assembly(
        self, accession: str, dest_dir: Path, include_rna: bool = True,
        include_gff3: bool = True, include_gbff: bool = True,
        include_types_override: Optional[List[str]] = None,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Dict[str, Path]:
        if include_types_override:
            types = list(include_types_override)
        else:
            types = ["GENOME_FASTA", "PROT_FASTA", "CDS_FASTA", "SEQUENCE_REPORT"]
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

        prot_fasta = self._get_text(
            f"{self.EUTILS_BASE}/efetch.fcgi",
            params={**base_params, "db": "protein", "id": acc, "rettype": "fasta", "retmode": "text"},
        )
        if not prot_fasta.lstrip().startswith(">"):
            raise RuntimeError(f"NCBI did not return valid protein FASTA for {acc}")
        prot_path = dest_dir / f"{acc}_protein.faa"
        atomic_write_text(prot_path, prot_fasta)
        result["files"]["protein_fasta"] = str(prot_path)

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
