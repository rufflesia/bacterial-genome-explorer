from __future__ import annotations

import os
import unittest
from app.infrastructure.ncbi.api_engine import NCBIAPIEngine


@unittest.skipUnless(os.environ.get("BGE_RUN_LIVE_NCBI") == "1", "Live NCBI test skipped offline (set BGE_RUN_LIVE_NCBI=1 to run)")
class TestLiveNCBI(unittest.TestCase):
    def test_live_assembly_lookup_ecoli(self):
        api = NCBIAPIEngine(lambda: os.environ.get("NCBI_API_KEY", ""), lambda: "researcher@example.org")
        results = api.search_assemblies("GCA_000005845.2", limit=5)
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0]["primary_accession"], "GCA_000005845.2")
