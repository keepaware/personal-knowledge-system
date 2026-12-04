"""The synthetic tools should be reproducible and never use an existing library."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts.benchmark import run_benchmark
from scripts.generate_synthetic import generate_dataset


class SyntheticBenchmarks(unittest.TestCase):
    def test_generator_is_repeatable_and_does_not_replace_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first"
            zip_one, updates_one = generate_dataset(first, 40, 10, 8)
            zip_two, updates_two = generate_dataset(root / "second", 40, 10, 8)
            self.assertEqual(zip_one.read_bytes(), zip_two.read_bytes())
            self.assertEqual(updates_one.read_bytes(), updates_two.read_bytes())
            with ZipFile(zip_one) as package:
                records = json.loads(package.read("notes.json"))
                self.assertEqual(len(records["notes"]), 40)
                self.assertEqual(len(records["albums"]), 10)
                self.assertEqual(len(records["notes"][0]["albums"]), 2)
                self.assertIn("media/ritual.jpg", package.namelist())
                self.assertIn("media/reflection.mp4", package.namelist())
            with self.assertRaises(FileExistsError):
                generate_dataset(first, 40, 10, 8)
            self.assertEqual(zip_one.read_bytes(), zip_two.read_bytes())

    def test_benchmark_checks_exact_results_and_restores_in_temp_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = root / "do-not-touch"
            existing.mkdir()
            marker = existing / "library.sqlite3"
            marker.write_bytes(b"must not read or write this file")
            with patch.dict("os.environ", {"PKS_DATA_DIR": str(existing)}):
                result = run_benchmark(710, 30, 12, root)
            self.assertEqual(result["initial_import"]["counts"]["imported"], 710)
            self.assertEqual(result["duplicate_import"]["counts"]["duplicate"], 710)
            self.assertEqual(result["versions"]["snapshots"], 722)
            self.assertEqual(result["albums"]["album_count"], 30)
            self.assertTrue(result["albums"]["all_album_filters_exact"])
            self.assertEqual(result["searches"][0]["hits"], 102)
            self.assertTrue(all(report["exact_match"] for report in result["searches"]))
            self.assertEqual(result["backup_restore"]["restored_unique_media_files"], 2)
            self.assertTrue(result["backup_restore"]["restored_database_and_blobs_exact"])
            self.assertEqual(list(root.iterdir()), [existing])
            self.assertEqual(marker.read_bytes(), b"must not read or write this file")
