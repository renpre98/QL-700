"""Versandmarken mit nachgebauten Seiten prüfen."""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import barcode
from PIL import Image, ImageDraw, ImageFont
from PyQt6.QtWidgets import QApplication

from ql_etikett import shipping
from ql_etikett.design import render

app = QApplication.instance() or QApplication([])
K = 600 / 25.4
A, B = "4034812345678901", "00340434161094042557"


def mm(*v):
    return tuple(round(x * K) for x in v)


def code(text, module=0.33, height=25):
    bars = barcode.get_barcode_class("code128")(text).build()[0]
    im = Image.new("L", mm(len(bars) * module, height), 255)
    d = ImageDraw.Draw(im)
    for i, c in enumerate(bars):
        if c == "1":
            d.rectangle((round(i * module * K), 0, round((i + 1) * module * K) - 1, im.height), fill=0)
    return im


def label(frame):
    """Aufrechte Marke, 105 × 160 mm."""
    im = Image.new("L", mm(105, 160), 255)
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(100)
    if frame:
        d.rectangle((0, 0, im.width - 1, im.height - 1), outline=0, width=8)
    for i in range(12):
        d.text(mm(6, 5 + i * 7), f"Zeile {i} Empfänger Musterstraße", font=font, fill=0)
    im.paste(code(A), mm(8, 98))
    im.paste(code(B), mm(8, 129))
    return im


class Shipping(unittest.TestCase):
    def check(self, page, expected, max_length):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "marke.pdf")
            page.save(path, resolution=600)
            ship = shipping.Shipment(path)
        items = shipping.to_items(ship.parts())
        codes = {c for i in items for c in i.p["codes"]}
        self.assertEqual(codes, set(expected))
        width = max(i.rect().right() for i in items)
        self.assertLess(width / shipping.DPMM, max_length)
        self.assertLessEqual(max(i.rect().bottom() for i in items), shipping.HEIGHT)
        self.assertEqual(shipping.readable(render(items, width, shipping.HEIGHT), codes), [])
        return ship

    def test_half_page_with_receipt(self):
        for frame in (True, False):
            for turn in (90, 270):
                with self.subTest(frame=frame, turn=turn):
                    page = Image.new("L", mm(210, 297), 255)
                    page.paste(label(frame).rotate(turn, expand=True), mm(20, 20))
                    d = ImageDraw.Draw(page)
                    d.line(mm(5, 148, 205, 148), fill=0, width=6)
                    d.text(mm(20, 200), "BELEG", font=ImageFont.load_default(300), fill=0)
                    ship = self.check(page, (A, B), 150)
                    l, t, r, b = ship.region
                    self.assertLess(min(r - l, b - t) / K, 135)  # Beleg ist abgetrennt

    def test_codes_in_two_directions(self):
        page = Image.new("L", mm(180, 110), 255)
        ImageDraw.Draw(page).text(mm(70, 40), "Empfänger", font=ImageFont.load_default(200), fill=0)
        page.paste(code(B).rotate(270, expand=True), mm(8, 8))
        page.paste(code("48110023456", height=15), mm(60, 85))
        self.check(page, (B, "48110023456"), 180)

    def test_repeated_side_codes(self):
        page = Image.new("L", mm(148, 210), 255)
        page.paste(label(False), mm(22, 30))
        side = code(B, height=8)
        page.paste(side.rotate(90, expand=True), mm(3, 100))
        page.paste(side.rotate(270, expand=True), mm(136, 100))
        self.check(page, (A, B), 150)

    def test_page_without_codes(self):
        self.check(label(True).crop((0, 0) + mm(105, 90)), (), 120)


if __name__ == "__main__":
    unittest.main()
