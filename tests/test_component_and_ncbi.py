from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.domain.models.entities import ComponentStatus, DownloadEngineMode
from app.infrastructure.database.repository import DatabaseRepository
from app.infrastructure.downloads.download_manager import DownloadVerificationError
from app.infrastructure.ncbi.api_engine import NCBIAPIEngine
from app.infrastructure.ncbi.cli_engine import NCBIDatasetsCLIEngine
from app.infrastructure.ncbi.manager import NCBIManager
from app.infrastructure.tools.component_manager import ComponentManager
from app.infrastructure.tools.system_probe import probe_system


class FakeDownloader:
    def __init__(self, payload: bytes):
        self.payload = payload

    def download_file(self, url, destination, expected_sha256=None, task_handle=None, on_progress=None, headers=None):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.payload)
        actual = hashlib.sha256(self.payload).hexdigest()
        if expected_sha256 and actual.lower() != expected_sha256.lower():
            destination.unlink(missing_ok=True)
            raise DownloadVerificationError("SHA256 mismatch")
        return destination, actual


class TestComponentManagerAndNCBI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = DatabaseRepository(self.root / "db.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_system_probe_offline(self):
        rep = probe_system(self.root / "data", self.root / "tools", check_network=False)
        self.assertIn(rep.normalized_platform, ("linux", "macos", "windows"))
        self.assertIn(rep.normalized_arch, ("x64", "arm64"))
        self.assertTrue(rep.storage_writable)
        self.assertGreater(rep.free_disk_gb, 0.0)

    def test_component_install_checksum_reject_and_rollback(self):
        v1_payload = b"#!/bin/sh\necho datasets 16.0.0\nexit 0\n"
        v1_sha = hashlib.sha256(v1_payload).hexdigest()
        cm = ComponentManager(self.root / "tools", self.repo, downloader=FakeDownloader(v1_payload))
        self.assertFalse(cm.is_url_trusted("https://evil.example.com/datasets"))
        self.assertTrue(cm.is_url_trusted("https://ftp.ncbi.nlm.nih.gov/pub/datasets/command-line/v2/linux-amd64/datasets"))
        self.assertTrue(cm._verify_binary_runnable(Path(sys.executable), ("--version",)))
        self.assertTrue(cm.is_supported_on_current_platform("ncbi_datasets"))
        self.assertTrue(cm.is_supported_on_current_platform("blast_plus"))

        # Verify dynamic rebinding of tools directory (used when user picks custom folder in Setup Wizard)
        custom_tools = self.root / "custom_workspace" / "tools"
        cm.set_tools_dir(custom_tools)
        self.assertEqual(cm.tools_dir, custom_tools)

        with patch.object(cm, "_verify_binary_runnable", return_value=True):
            rec = cm.install_component("ncbi_datasets", expected_sha256=v1_sha)
            self.assertEqual(rec.status, ComponentStatus.VERIFIED)
            self.assertIsNotNone(rec.install_path)
            self.assertTrue(str(rec.install_path).startswith(str(custom_tools)))

            cm.downloader = FakeDownloader(b"CORRUPTED_BINARY")
            with self.assertRaises(DownloadVerificationError):
                cm.install_component("ncbi_datasets", expected_sha256="0" * 64)

        restored_exe = cm.get_executable_path("ncbi_datasets")
        self.assertIsNotNone(restored_exe)
        self.assertEqual(Path(restored_exe).read_bytes(), v1_payload)

    def test_ncbi_automatic_fallback_from_cli_to_api_and_validation(self):
        cli = NCBIDatasetsCLIEngine(lambda: None, lambda: "")
        api = NCBIAPIEngine(lambda: "", lambda: "test@example.org")
        api.download_assembly = MagicMock(return_value={"protein_fasta": self.root / "p.faa"})

        mgr = NCBIManager(cli, api, lambda: DownloadEngineMode.AUTOMATIC)
        self.assertEqual(mgr.select_engine().engine_name, "api")

        files, used = mgr.download_assembly("GCF_000006885.1", self.root / "dl")
        self.assertEqual(used, "api")
        self.assertIn("protein_fasta", files)

        vr_ok = mgr.validate_organism_match(
            1, "Streptococcus pneumoniae",
            {"primary_accession": "GCF_000006885.1", "organism_name": "Streptococcus pneumoniae TIGR4", "taxonomy_id": 170187}
        )
        self.assertTrue(vr_ok.is_match)

        vr_bad = mgr.validate_organism_match(
            1, "Bacillus subtilis",
            {"primary_accession": "GCF_000006885.1", "organism_name": "Streptococcus pneumoniae TIGR4", "taxonomy_id": 170187}
        )
        self.assertFalse(vr_bad.is_match)
        self.assertEqual(vr_bad.mismatch_type, "ORGANISM_NAME_MISMATCH")
