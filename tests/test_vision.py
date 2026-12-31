import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from sysadmin_toolkit.core import InputError, INVENTORY_COLUMNS, load_csv
from sysadmin_toolkit.vision import Word, parse_tsv, recognize, match_photo, build_index

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def word(text, confidence=95, line=1):
    return Word(text, confidence, (10, 20, 100, 25), (1, 1, 1, line))


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.inventory = load_csv(EXAMPLES / "vision-inventory.csv", INVENTORY_COLUMNS)

    def test_exact_id_with_coordinates(self):
        result = match_photo([word("PRN-001:")], self.inventory)
        self.assertEqual(result["status"], "match_candidate")
        self.assertEqual(result["candidate_asset_ids"], ["PRN-001"])
        self.assertEqual(result["asset_id_evidence"][0]["box"], [10, 20, 100, 25])
        self.assertTrue(result["review_required"])

    def test_no_fuzzy_id_guess(self):
        result = match_photo([word("PRN-0O1"), word("XPRN-001")], self.inventory)
        self.assertEqual(result["status"], "unmatched")

    def test_serial_recovers_misread_id(self):
        result = match_photo([word("PRN-0O1"), word("SERIAL:", line=2),
                              word("DEMO123456", line=2)], self.inventory)
        self.assertEqual(result["candidate_asset_ids"], ["PRN-001"])
        self.assertEqual(result["asset_id_evidence"], [])
        self.assertEqual(result["serial_candidates"], ["DEMO123456"])

    def test_serial_without_label_not_used(self):
        self.assertEqual(match_photo([word("DEMO123456")], self.inventory)["status"], "unmatched")

    def test_low_confidence_rejected(self):
        result = match_photo([word("PRN-001", 50), word("SERIAL:"), word("DEMO123456", 60)],
                             self.inventory)
        self.assertEqual(result["status"], "unmatched")
        self.assertEqual(result["serial_candidates"], [])

    def test_conflicting_serial_and_asset(self):
        result = match_photo([word("PRN-001"), word("SERIAL:"), word("DEMO876543")], self.inventory)
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["candidate_asset_ids"], ["PRN-001", "TC-456"])

    def test_duplicate_serial_is_ambiguous(self):
        duplicate = dict(self.inventory[1], serial_number="DEMO123456")
        result = match_photo([word("S/N:"), word("DEMO123456")], [self.inventory[0], duplicate])
        self.assertEqual(result["status"], "ambiguous")

    def test_multiple_ids(self):
        result = match_photo([word("PRN-001"), word("TC-456")], self.inventory)
        self.assertEqual(result["status"], "ambiguous")

    def test_no_text(self):
        self.assertEqual(match_photo([], self.inventory)["status"], "no_text")

    def test_nan_confidence_rejected(self):
        with self.assertRaises(InputError):
            match_photo([word("PRN-001")], self.inventory, minimum_confidence=float("nan"))

    def test_duplicate_asset_id_rejected(self):
        with self.assertRaises(InputError):
            build_index(self.inventory + self.inventory[:1])

    def test_tsv_parse(self):
        rows = parse_tsv(HEADER + "5\t1\t1\t1\t2\t1\t10\t20\t30\t40\t91.5\tPRN-001\n")
        self.assertEqual(rows, [Word("PRN-001", 91.5, (10, 20, 30, 40), (1, 1, 1, 2))])

    def test_bad_tsv(self):
        with self.assertRaises(InputError):
            parse_tsv("not a tsv")

    def test_tsv_nonfinite(self):
        with self.assertRaises(InputError):
            parse_tsv(HEADER + "5\t1\t1\t1\t2\t1\t10\t20\t30\t40\tnan\tPRN-001\n")

    def test_no_tesseract(self):
        with patch("sysadmin_toolkit.vision.shutil.which", return_value=None):
            with self.assertRaisesRegex(InputError, "not installed"):
                recognize(EXAMPLES / "synthetic-label.png")

    def test_invalid_language(self):
        with self.assertRaises(InputError):
            recognize(EXAMPLES / "synthetic-label.png", lang="-c")

    @unittest.skipUnless(shutil.which("tesseract"), "optional Tesseract not installed")
    def test_real_ocr(self):
        result = match_photo(recognize(EXAMPLES / "synthetic-label.png"), self.inventory)
        self.assertEqual(result["status"], "match_candidate", result)
        self.assertEqual(result["candidate_asset_ids"], ["PRN-001"])
        self.assertEqual(result["serial_candidates"], ["DEMO123456"])

    @unittest.skipUnless(shutil.which("tesseract"), "optional Tesseract not installed")
    def test_cli_batch(self):
        import json
        result = subprocess.run(
            [sys.executable, "-m", "sysadmin_toolkit", "inventory-vision",
             "--inventory", str(EXAMPLES / "vision-inventory.csv"),
             "--image", str(EXAMPLES / "synthetic-label.png"),
             "--image", str(EXAMPLES / "synthetic-label.png")],
            cwd=ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["candidate_asset_ids"] == ["PRN-001"] for r in rows))


if __name__ == "__main__":
    unittest.main()
