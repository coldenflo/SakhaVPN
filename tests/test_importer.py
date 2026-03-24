import os
import tempfile
import unittest


class ImporterSmokeTest(unittest.TestCase):
    def test_import_script_exists(self):
        self.assertTrue(os.path.exists("scripts/import_legacy.py"))


if __name__ == "__main__":
    unittest.main()

