"""Prüft Druckdaten und Rendering ohne Drucker.  Start: .venv/bin/python -m unittest"""
import os
import struct
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PyQt6.QtWidgets import QApplication

from ql_etikett import ql
from ql_etikett.app import LabelScene
from ql_etikett.design import LabelItem
from ql_etikett.labels import BY_ID, LABELS

app = QApplication.instance() or QApplication([])


class Encode(unittest.TestCase):
    def test_single_dot_position(self):
        lab = BY_ID["62"]
        img = Image.new("1", (696, 200), 1)
        img.putpixel((695, 0), 0)  # ganz rechts
        data = ql.encode_job(img, lab)
        first = data.index(b"g\x00\x5a") + 3
        self.assertEqual(data[first + 1], 0x80 >> 4)  # Punkt 12 von rechts
        self.assertEqual(sum(data[first:first + 90]), 0x08)

    def test_all_labels_fit_head(self):
        for l in LABELS:
            self.assertLessEqual(l.printable[0] + l.offset_right, ql.HEAD_DOTS, l.id)
            data = ql.encode_job(Image.new("1", (l.printable[0], l.printable[1] or 300), 1), l, copies=2)
            self.assertEqual(data[-1:], b"\x1a")
            lines = struct.unpack_from("<L", data, data.index(b"\x1biz") + 7)[0]
            self.assertEqual(lines, l.printable[1] or 300)

    def test_status(self):
        raw = bytearray(32)
        raw[:3], raw[9], raw[10], raw[17] = b"\x80\x20B", 0x10, 29, 90
        st = ql.parse_status(bytes(raw))
        self.assertEqual((st.width_mm, st.length_mm, st.errors), (29, 90, ["Deckel ist offen"]))


class Orientation(unittest.TestCase):
    def test_landscape_is_wide(self):
        from ql_etikett.app import MainWindow
        w = MainWindow()
        for l in LABELS:
            if l.continuous or l.width_mm == l.length_mm:
                continue
            w.panel.l_type.setCurrentIndex(w.panel.l_type.findData(l.id))
            for index in (0, 1):
                w.panel.l_orient.setCurrentIndex(index)
                w.panel._label_edit()
                pw, ph = w.scene.page_size()
                self.assertEqual(pw > ph, index == 0, l.id)
                self.assertEqual(w.panel.l_orient.currentIndex(), index)
        w.scene.selectionChanged.disconnect()


class Scene(unittest.TestCase):
    def test_render_sizes_and_roundtrip(self):
        for l in LABELS:
            for landscape in (True, False):
                s = LabelScene()
                s.label, s.landscape = l, landscape
                for k, w in (("text", 1), ("qr", 80), ("barcode", 400), ("rect", 50)):
                    s.addItem(LabelItem(k, w, 80))
                img = s.render_print()
                self.assertEqual(img.width, l.printable[0])
                ql.encode_job(img, l)
                t = LabelScene()
                t.load_dict(s.to_dict())
                self.assertEqual(t.render_print().tobytes(), img.tobytes())

    def test_barcode_is_crisp_when_rotated(self):
        s = LabelScene()
        s.landscape = False
        a = LabelItem("barcode", 400, 100, show_text=False)
        s.addItem(a)
        flat = s.render_print().crop((0, 0, 400, 100))
        a.rotate_to(90)
        turned = s.render_print().crop((0, 0, 100, 400)).transpose(Image.Transpose.ROTATE_90)
        self.assertEqual(flat.tobytes(), turned.tobytes())


if __name__ == "__main__":
    unittest.main()
