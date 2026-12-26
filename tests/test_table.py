"""Seriendruck aus CSV und Excel."""
import datetime
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import openpyxl
import zxingcpp
from PIL import ImageOps
from PyQt6.QtWidgets import QApplication

from ql_etikett import table
from ql_etikett.app import LabelScene
from ql_etikett.design import LabelItem, numbers
from ql_etikett.labels import BY_ID

app = QApplication.instance() or QApplication([])


class Reading(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def csv(self, data):
        p = self.dir / "a.csv"
        p.write_bytes(data)
        return table.read(p)

    def test_csv_variants(self):
        for data in ("Name;Ort\nMüller;Köln\n".encode("cp1252"), "\ufeffName,Ort\r\nMüller,Köln\r\n".encode(),
                     "sep=;\r\nName;Ort\r\nMüller;Köln\r\n".encode(), "Name\tOrt\nMüller\tKöln".encode("utf-16")):
            t = self.csv(data)
            self.assertEqual((t.headers, t.rows), (["Name", "Ort"], [{"Name": "Müller", "Ort": "Köln"}]))

    def test_csv_quotes_blank_and_duplicate_headers(self):
        t = self.csv('Name;;Name;\n"A; B";x;"zwei\nZeilen";\n;;;\nC;;;\n'.encode())
        self.assertEqual(t.headers, ["Name", "Spalte 2", "Name 2"])
        self.assertEqual(t.rows[0], {"Name": "A; B", "Spalte 2": "x", "Name 2": "zwei\nZeilen"})
        self.assertEqual(len(t.rows), 2)

    def test_errors(self):
        for data in (b"", b"Name;Ort\n"):
            with self.assertRaises(ValueError):
                self.csv(data)
        p = self.dir / "kaputt.xlsx"
        p.write_bytes(b"kein excel")
        with self.assertRaises(ValueError):
            table.read(p)

    def test_excel_values(self):
        b = openpyxl.Workbook()
        b.active.title = "Leer"
        ws = b.create_sheet("Daten")
        ws.append(["PLZ", "Preis", "Datum", "Menge", "Aktiv", "Text", "Faktor"])
        ws.append([1067, 3.5, datetime.datetime(2026, 12, 24), 5.0, True, "007", 0.25])
        ws["A2"].number_format, ws["B2"].number_format = "00000", "#,##0.00\\ €"
        p = self.dir / "a.xlsx"
        b.save(p)
        self.assertEqual(table.sheets(p), ["Daten"])
        self.assertEqual(list(table.read(p, "Daten").rows[0].values()),
                         ["01067", "3,50", "24.12.2026", "5", "Ja", "007", "0,25"])


class Merge(unittest.TestCase):
    def test_fill(self):
        row = {"Titel": "", "Name": "Eva", "Zusatz": "", "Ort": "Ulm"}
        self.assertEqual(table.fill("{Titel} {name}\n{Zusatz}\n\n{Ort} {x}", row), "Eva\n\nUlm {x}")
        self.assertEqual(table.fill("Zusatz: {Zusatz}", row), "Zusatz:")
        self.assertEqual([m[0] for m in numbers("{Spalte 3} Nr 7")], ["7"])

    def scene(self, *items, label="29x90"):
        s = LabelScene()
        s.label = BY_ID[label]
        for i in items:
            s.addItem(i)
        rows = [{"Name": "Eva", "EAN": "400638133393"},
                {"Name": "Maximiliane Musterfrau-Beispielhausen", "EAN": "590123412345"}]
        s.table = table.Table("x.csv", "", ["Name", "EAN"], rows)
        return s, rows

    def test_codes_and_numbers(self):
        qr = LabelItem("qr", 300, 300, text="{Name}/9", num=0)
        ean = LabelItem("barcode", 500, 200, text="{EAN}", type="ean13")
        ean.setPos(400, 0)
        self.assertTrue(ean.pending)
        s, rows = self.scene(qr, ean)
        self.assertTrue(s.is_merge())
        self.assertEqual(s.merge_problems(), ([], []))
        got = []
        for c in s.series(2, 1, rows=rows):
            self.assertEqual(c.problems(), ([], []))
            img = ImageOps.expand(c.render_print().convert("L"), 60, 255)
            got.append(sorted(r.text[:12] for r in zxingcpp.read_barcodes(img)))
        self.assertEqual(got, [["400638133393", "Eva/9"], ["590123412345", "Maximiliane "]])
        self.assertEqual(qr.p["text"], "{Name}/9")

    def test_shrink_long_text(self):
        for shrink in (True, False):
            for align in ("left", "center", "right"):
                with self.subTest(shrink=shrink, align=align):
                    i = LabelItem("text", text="{Name}", size=30.0, align=align, shrink=shrink)
                    s, rows = self.scene(i)
                    i.setPos(300, 80)
                    short, long = list(s.series(2, 1, rows=rows))
                    self.assertEqual(short.label_items()[0].p["size"], 30)
                    self.assertEqual(bool(long.problems()[1]), not shrink)

    def test_neighbours_stay_free(self):
        for shrink in (True, False):
            i = LabelItem("text", text="{Name}", size=16.0, shrink=shrink)
            qr = LabelItem("qr", 200, 200, text="{EAN}")
            s, rows = self.scene(i, qr)
            i.setPos(0, 80)
            qr.setPos(600, 50)
            _, long = list(s.series(2, 1, rows=rows))
            t, q = sorted(long.label_items(), key=lambda x: x.kind != "text")
            self.assertEqual(t.rect().intersects(q.rect()), not shrink)
            self.assertEqual("Text überdeckt QR-Code." in long.problems()[1], not shrink)

    def test_unknown_column(self):
        s, _ = self.scene(LabelItem("text", text="{Name} {Farbe}"))
        self.assertEqual(len(s.merge_problems()[1]), 1)


if __name__ == "__main__":
    unittest.main()
