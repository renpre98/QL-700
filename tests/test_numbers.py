"""Fortlaufende Nummern."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import zxingcpp
from PIL import ImageOps
from PyQt6.QtWidgets import QApplication

from ql_etikett import ql
from ql_etikett.app import LabelScene
from ql_etikett.design import LabelItem, count_up
from ql_etikett.labels import BY_ID

app = QApplication.instance() or QApplication([])


class Numbers(unittest.TestCase):
    def test_count_up(self):
        self.assertEqual(count_up("Regal 009", 0, 1), "Regal 010")
        self.assertEqual(count_up("99", 0, 1), "100")
        self.assertEqual(count_up("Regal 3\nM6 x 40", 0, 2), "Regal 5\nM6 x 40")
        self.assertEqual(count_up("Regal 3", 1, 2), "Regal 3")
        self.assertEqual(count_up("Regal 3", -1, 2), "Regal 3")

    def scene(self, *items):
        s = LabelScene()
        for i in items:
            s.addItem(i)
        return s

    def test_series_codes_and_original(self):
        qr = LabelItem("qr", 300, 300, text="LAG-0099", num=0)
        code = LabelItem("barcode", 600, 200, text="400638133393", type="ean13", num=0)
        full = LabelItem("barcode", 600, 200, text="4006381333931", type="ean13", num=0)
        code.setPos(330, 0)
        full.setPos(330, 300)
        s = self.scene(qr, code, full)
        before = s.to_dict()
        seen = []
        for c in s.series(3, 1):
            img = ImageOps.expand(c.render_print().convert("L"), 60, 255)
            seen.append(sorted({r.text for r in zxingcpp.read_barcodes(img)}))
        self.assertEqual([x[-1] for x in seen], ["LAG-0099", "LAG-0100", "LAG-0101"])
        self.assertEqual([[t[:12] for t in x[:-1]] for x in seen],
                         [["400638133393"], ["400638133394"], ["400638133395"]])
        self.assertEqual(s.to_dict(), before)

    def test_alignment_is_kept(self):
        for rot in (0, 90, 180, 270):
            for align in ("left", "center", "right"):
                with self.subTest(rot=rot, align=align):
                    i = LabelItem("text", rot=rot, text="9", size=12.0, align=align, num=0)
                    i.setPos(40, 50)
                    s = self.scene(i)
                    copy = next(s.series(2, 1, 1))
                    r, o = copy.label_items()[0].rect(), i.rect()
                    side = {"left": 0, "center": 1, "right": 2}[align]
                    if rot in (180, 270):
                        side = 2 - side
                    pick = (lambda q: (q.top(), q.center().y(), q.bottom())) if rot % 180 else (
                        lambda q: (q.left(), q.center().x(), q.right()))
                    self.assertAlmostEqual(pick(r)[side], pick(o)[side], delta=1)

    def test_centered_stays_centered(self):
        s = LabelScene()
        s.label = BY_ID["29x90"]
        i = LabelItem("text", text="Nr. 9", num=0)
        s.addItem(i)
        w, h = s.page_size()
        i.setPos((w - i.w) / 2, (h - i.h) / 2)
        copy = next(s.series(2, 1, 1))
        r = copy.label_items()[0].rect()
        self.assertAlmostEqual(r.center().x(), w / 2, delta=1)

    def test_job_pages(self):
        s = self.scene(LabelItem("text", text="9", num=0, size=60.0))
        images = [c.render_print() for c in s.series(3, 1)]
        self.assertNotEqual(images[0].height, 0)
        job = ql.encode_job(images, s.label, copies=2)
        single = [ql.encode_job(i, s.label) for i in images]
        head = len(ql.RESET)
        self.assertEqual(len(job), head + 2 * sum(len(x) - head for x in single))
        self.assertEqual(job.count(b"\x1biz"), 6)


if __name__ == "__main__":
    unittest.main()
