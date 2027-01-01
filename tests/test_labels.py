"""Synthetic label tests; no workplace assets, identifiers or photos."""
import importlib.util
import shutil
import subprocess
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

    def test_russian_label_fields_and_exact_script(self):
        from sysadmin_toolkit.vision import match_photo
        w=words("Системный блок", "Изготовитель: Пример", "Модель: ДЕМО-42",
                "Инв. № INV-00042", "Зав. № АБ-0012", "МАС-адрес: 020000000012",
                "Дата производства: 09/2022", "Диагональ: 24", "Сделано в России")
        result=extract_label_fields(w)
        self.assertEqual(result["asset_id"],"INV-00042")
        self.assertEqual(result["manufacturer"],"Пример")
        self.assertEqual(result["model"],"ДЕМО-42")
        self.assertEqual(result["mac_addresses"],"02:00:00:00:00:12")
        self.assertIn("Дата производства: 09/2022",result["description"])
        self.assertIn("Диагональ: 24",result["description"])
        self.assertIn("Сделано в России",result["description"])
        self.assertEqual(serial_candidates(w,80),["АБ-0012"])
        self.assertEqual(classify_label(w),"computer")
        inventory=[{"asset_id":"DEMO-1","serial_number":"AБ-0012"},
                   {"asset_id":"DEMO-2","serial_number":"АБ-0012"}]
        self.assertEqual(match_photo(w,inventory)["candidate_asset_ids"],["DEMO-2"])

    def test_russian_abbreviations_and_unlabeled_numbers(self):
        for prefix in ("Серийный номер:","Сер. №", "Заводской №", "Зав. номер:"):
            with self.subTest(prefix=prefix):
                self.assertEqual(serial_candidates(words(prefix+" 00001234"),80),["00001234"])
        for prefix in ("Инвентарный номер:","Инвентарный номер", "Инвентарный №", "Инв. №", "Инв №"):
            with self.subTest(prefix=prefix):
                self.assertEqual(extract_label_fields(words(prefix+" 00001234"))["asset_id"],"00001234")
        for line in ("№ 123456", "Серийный номер", "Serial number", "S/N: DEMO@123", "Сер. № АБ-12@34", "Сер. № ? 123456"):
            with self.subTest(line=line):
                self.assertEqual(serial_candidates(words(line),80),[])
        self.assertEqual(extract_label_fields(words("№ 123456"))["asset_id"],"")
        self.assertEqual(extract_label_fields(words("Инв. № ИНВ-001"))["asset_id"],"")
        self.assertEqual(serial_candidates(words("Сер. №00001234"),80),["00001234"])

    def test_russian_credential_lines_are_not_searchable(self):
        from sysadmin_toolkit.vision import match_photo
        w=words("Логин: DEMO-LOGIN", "Пароль: DEMO-SECRET", "Ключ сети: DEMO-KEY",
                "ПИН код: 123456", "Имя пользователя: DEMO-USER", "Пароль: S/N: DEMO-SECRET",
                "Сер. № 00001234")
        result=match_photo(w,[{"asset_id":"DEMO-SECRET"}])
        self.assertEqual(result["serial_candidates"],["00001234"])
        self.assertEqual(result["candidate_asset_ids"],[])
        self.assertNotIn("DEMO-",result["ocr_text"])
        self.assertEqual(serial_candidates(w,80),["00001234"])

    @unittest.skipUnless(PIL and shutil.which("tesseract"),"Pillow/Tesseract required")
    def test_real_bilingual_ocr(self):
        from PIL import ImageFont
        from training.benchmark_labels import draw_label
        available=subprocess.run(["tesseract","--list-langs"],capture_output=True,text=True,check=True).stdout.splitlines()
        if "rus" not in available: self.skipTest("Russian traineddata unavailable")
        try: font=ImageFont.truetype("DejaVuSans.ttf",36)
        except OSError: self.skipTest("DejaVu Sans font unavailable")
        image=draw_label(("Сервер","Серийный номер: 870123456","Инвентарный номер: 00012345"),font.path)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"label.png"; image.save(path)
            w=recognize_label(path,lang="eng+rus")
            self.assertEqual(serial_candidates(w,80),["870123456"])
            self.assertEqual(extract_label_fields(w)["asset_id"],"00012345")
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
