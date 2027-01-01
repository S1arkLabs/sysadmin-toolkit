"""Synthetic label tests; no workplace assets, identifiers or photos."""
import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sysadmin_toolkit.core import InputError
from sysadmin_toolkit.vision import (Word, extract_label_fields, classify_label, serial_candidates,
                                    recognize_label, barcode_evidence, normalize_macs)
ROOT=Path(__file__).resolve().parents[1]
PIL=bool(importlib.util.find_spec("PIL"))
ZX=bool(importlib.util.find_spec("zxingcpp"))


def words(*lines):
    return [Word(t,95,(1,1,1,1),(1,1,1,i)) for i,line in enumerate(lines) for t in line.split()]


class LabelTests(unittest.TestCase):
    def test_multiple_mac_distinct_from_serial(self):
        w=words("Manufacturer: Example Corp","Model: Demo-42","Network Attached Storage","S/N: FAKE-SERIAL",
                "MAC: 020000000001","MAC Address 2: 02-00-00-00-00-02","MAC: 02:00:00:00:00:01")
        result=extract_label_fields(w)
        self.assertEqual(result["mac_addresses"],"02:00:00:00:00:01; 02:00:00:00:00:02")
        self.assertEqual(result["model"],"Demo-42")
        self.assertEqual(serial_candidates(w,80),["FAKE-SERIAL"])
        self.assertEqual(classify_label(w),"nas")

    def test_service_tag_and_additional_fields(self):
        w=words("Dell EMC", "PowerEdge R999", "Service Tag: EXAMPLE", "Express Service Code: 123456789",
                "MFG YR 2020", "DC Input: 12V", "Made in Exampleland")
        result=extract_label_fields(w)
        self.assertEqual(result["manufacturer"],"Dell EMC")
        self.assertEqual(result["model"],"PowerEdge R999")
        self.assertEqual(serial_candidates(w,80),["EXAMPLE"])
        self.assertIn("MFG YR 2020",result["description"])
        self.assertIn("Express Service Code",result["description"])
        self.assertEqual(classify_label(w),"server")

    def test_orthogonal_metadata_enrichment_is_conservative(self):
        from sysadmin_toolkit.vision import _enrich_rotations
        base=words("Service Tag: EXAMPLE")
        result=_enrich_rotations(base,[words("Model: DEMO-42"),words("Manufacturer: Example Corp")])
        self.assertEqual(extract_label_fields(result)["model"],"DEMO-42")
        self.assertEqual(extract_label_fields(result)["manufacturer"],"Example Corp")
        conflict=_enrich_rotations(base,[words("Model: DEMO-42"),words("Model: DEMO-43")])
        self.assertEqual(extract_label_fields(conflict)["model"],"")

    def test_mac_validation(self):
        self.assertEqual(normalize_macs("02-00-00-00-00-01,020000000001"),"02:00:00:00:00:01")
        with self.assertRaises(InputError): normalize_macs("invalid")

    @unittest.skipUnless(PIL and shutil.which("tesseract"),"Pillow/Tesseract required")
    def test_rotated_synthetic_label(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            for angle in (0,90,180,270):
                p=Path(d)/"label.png"
                Image.open(ROOT/"examples/synthetic-label.png").rotate(angle,expand=True).save(p)
                found=recognize_label(p)
                self.assertEqual(serial_candidates(found,80),["DEMO123456"],angle)
                self.assertTrue(all(min(w.box)>=0 for w in found))

    @unittest.skipUnless(PIL and shutil.which("tesseract"),"Pillow/Tesseract required")
    def test_deskewed_synthetic_label_and_box_bounds(self):
        from PIL import Image,ImageFont
        from sysadmin_toolkit.vision import _deskew_angle
        from training.benchmark_labels import draw_label
        try: font=ImageFont.truetype("DejaVuSans.ttf",36)
        except OSError: self.skipTest("DejaVu Sans font unavailable")
        image=draw_label(("Server","Manufacturer: Example Works","Model: DEMO-42","S/N: DESKEW123"),font.path)
        self.assertEqual(_deskew_angle(image),0)
        with tempfile.TemporaryDirectory() as d:
            for angle in (-9,11):
                rotated=image.rotate(angle,expand=True,resample=Image.Resampling.BICUBIC,fillcolor="white")
                self.assertLessEqual(abs(_deskew_angle(rotated)+angle),3)
                path=Path(d)/"label.png";rotated.save(path)
                found=recognize_label(path)
                self.assertEqual(serial_candidates(found,80),["DESKEW123"],angle)
                self.assertTrue(all(x>=0 and y>=0 and x+w<=rotated.width and y+h<=rotated.height
                                    for x,y,w,h in (word.box for word in found)))

    @unittest.skipUnless(PIL and ZX,"optional barcode decoder unavailable")
    def test_codes_confirm_identity_without_exposing_arbitrary_payload(self):
        import zxingcpp
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"code.png"
            def render(text,form):
                b=zxingcpp.write_barcode_to_image(zxingcpp.create_barcode(text,form),scale=4)
                Image.frombytes("L",(b.shape[1],b.shape[0]),bytes(memoryview(b))).save(p)
            render("DEMO1234",zxingcpp.BarcodeFormat.Code128)
            r=barcode_evidence(p,words("S/N: DEMO1234"),[])
            self.assertEqual(r["corroborated"],["serial_number"])
            render("DEMO-TEST",zxingcpp.BarcodeFormat.QRCode)
            r=barcode_evidence(p,[],[{"asset_id":"DEMO-TEST"}])
            self.assertEqual(r["candidate_asset_ids"],["DEMO-TEST"])
            render("WIFI:T:WPA;S:EXAMPLE;P:DO-NOT-STORE;;",zxingcpp.BarcodeFormat.QRCode)
            r=barcode_evidence(p,[],[])
            self.assertEqual(r["unclassified_count"],1)
            self.assertNotIn("DO-NOT-STORE",str(r))
