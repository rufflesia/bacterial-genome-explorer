from __future__ import annotations

from typing import Tuple


ERROR_RULES = [
    (
        ("429", "too many requests", "rate limit"),
        "NCBI API rate limit exceeded (default 3-5 requests/second without an API key).",
        "Open Settings and add a free NCBI API Key to increase the limit to 10 requests/second, or wait a few seconds and retry.",
    ),
    (
        ("ssl", "certificate_verify_failed", "tlsv1"),
        "TLS certificate verification failed, commonly caused by antivirus HTTPS scanning or a corporate proxy.",
        "The app automatically falls back to the native OS certificate store. If the error persists, verify system clock and firewall rules for api.ncbi.nlm.nih.gov.",
    ),
    (
        ("timed out", "timeout", "readtimeout"),
        "The remote NCBI server did not respond before the configured timeout.",
        "Check your internet connection or increase HTTP Timeout in Settings (e.g., to 120 seconds) for large genomes.",
    ),
    (
        ("connectionerror", "name or service not known", "getaddrinfo", "failed to establish a new connection"),
        "Unable to reach NCBI servers over the network.",
        "Verify internet connectivity and DNS access to api.ncbi.nlm.nih.gov and eutils.ncbi.nlm.nih.gov.",
    ),
    (
        ("404", "not found", "empty 200", "no assembly found", "did not return valid"),
        "The requested accession, organism name, or protein ID did not match any record in the selected database.",
        "Check the spelling, confirm RefSeq (GCF_) vs GenBank (GCA_) database selection, or verify the accession version suffix (.1 / .2).",
    ),
    (
        ("protein.faa", "no indexed proteins", "protein fasta"),
        "This assembly has no protein annotation file (common for unannotated GenBank GCA_ assemblies).",
        "Select the paired RefSeq (GCF_) assembly or filter Search results by 'Annotated' to ensure protein FASTA availability.",
    ),
    (
        ("permissionerror", "winerror 32", "access is denied"),
        "A local file is temporarily locked by another application or antivirus scanner.",
        "Close any open Excel/text editor holding the file and click Retry.",
    ),
    (
        ("sha256", "checksum"),
        "Downloaded file integrity verification failed (SHA256 mismatch).",
        "The corrupted file was automatically deleted for safety. Retry the download on a stable connection.",
    ),
]


def diagnose_error(message: str) -> Tuple[str, str]:
    low = (message or "").lower()
    for keywords, explanation, suggestion in ERROR_RULES:
        if any(k in low for k in keywords):
            return explanation, suggestion
    return (
        "An unexpected operation error occurred during execution.",
        "Inspect the log details and retry the operation. If using local files, verify file permissions and format.",
    )
