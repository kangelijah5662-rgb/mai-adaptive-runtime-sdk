"""Run the whole suite while redirecting only the legacy real lease to a private child."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from mai import LocalModel
from mai.daemon import dedicated

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(MAI_REAL="1", MAI_OLLAMA="1", MAI_MANAGED="1")
suite = unittest.defaultTestLoader.discover("tests")
with dedicated() as legacy:

    def isolated(self, endpoint, body=None):
        return legacy.call(endpoint, body)

    with patch.object(LocalModel, "api", isolated):
        result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if result.wasSuccessful() and not result.skipped else 1)
