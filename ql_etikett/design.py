"""Etikettenobjekte und Rendering. Szeneneinheit = ein Druckpunkt."""
import base64
import io
import re
import subprocess
import tempfile
from pathlib import Path

import barcode
import segno
from barcode.errors import BarcodeError
from PIL import Image, ImageChops, ImageOps
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QGraphicsItem

from . import table
from .labels import DPMM

# num: welche Zahl im Text beim Drucken hochzählt (0 = erste, -1 = keine)
PT = 300 / 72  # Druckpunkte pro Schriftpunkt
HANDLE = 22
SNAP = 8

DEFAULTS = {
    "text": dict(text="Text", font="DejaVu Sans", size=24.0, bold=False, italic=False, align="left", num=-1, shrink=True),
    "image": dict(data="", dither=True, threshold=128, codes=[]),  # codes: müssen im Druck lesbar sein
    "qr": dict(text="https://", ec="m", num=-1),
    "barcode": dict(text="123456", type="code128", show_text=True, num=-1),
    "rect": dict(stroke=4, filled=False, radius=0),
}
NAMES = {"text": "Text", "image": "Bild", "qr": "QR-Code", "barcode": "Barcode", "rect": "Rahmen/Linie"}


def numbers(text):
    """Alle Zahlen im Text als Treffer mit Position, außer in Platzhaltern wie {Spalte 3}."""
    skip = [m.span() for m in table.FIELD.finditer(text)]
    return [m for m in re.finditer(r"[0-9]+", text) if not any(a <= m.start() < b for a, b in skip)]


def count_up(text, index, add, digits=None):
    """Zahl Nr. index um add erhöhen; führende Nullen bleiben erhalten.

    digits: nur so viele Stellen zählen (EAN: ohne Prüfziffer, die neu berechnet wird).
    """
    found = numbers(text)
    if not 0 <= index < len(found):
        return text
    m = found[index]
    old = m[0]
    if digits and len(old) == digits + 1:
        old = old[:digits]
    return text[:m.start()] + str(int(old) + add).zfill(len(old)) + text[m.end():]


def qimage_from_pil(img):
    img = img.convert("L")
    return QImage(img.tobytes(), img.width, img.height, img.width, QImage.Format.Format_Grayscale8).copy()


def pil_from_qimage(q):
    q = q.convertToFormat(QImage.Format.Format_Grayscale8)
    raw = q.constBits().asstring(q.sizeInBytes())
    return Image.frombuffer("L", (q.width(), q.height()), raw, "raw", "L", q.bytesPerLine(), 1).copy()


def trim(img):
    """Weißen Rand abschneiden."""
    box = ImageChops.invert(img.convert("L")).point(lambda v: 255 if v > 12 else 0).getbbox()
    return img.crop(box) if box else img


def load_image(path, page=1, crop=True, dpi=600):
    """Bild oder PDF-Seite als Graustufenbild, auf Wunsch mit abgeschnittenem Rand."""
    cut = trim if crop else (lambda im: im)
    if Path(path).suffix.lower() == ".pdf":
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "seite"
            r = subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", "-singlefile", "-f", str(page),
                                "-l", str(page), str(Path(path).absolute()), str(out)],
                               capture_output=True, text=True)
            png = out.with_suffix(".png")
            if r.returncode or not png.exists():
                raise ValueError(r.stderr.strip() or "PDF konnte nicht gelesen werden")
            with Image.open(png) as im:
                return cut(im.convert("L"))
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        return cut(Image.alpha_composite(bg, im).convert("L"))


def pdf_pages(path):
    out = subprocess.run(["pdfinfo", str(Path(path).absolute())], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith("Pages:"):
            return int(line.split()[1])
    return 1


def image_to_b64(img):
    img = img.copy()
    img.thumbnail((3000, 3000))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


class LabelItem(QGraphicsItem):
    """Objekt auf dem Etikett. (w, h) ist die Größe NACH der Drehung."""

    def __init__(self, kind, w=200, h=200, rot=0, **props):
        super().__init__()
        self.kind = kind
        self.w, self.h, self.rot = w, h, rot
        self.p = {**DEFAULTS[kind], **props}
        self.error = ""
        self._cache = None
        self._resize = None
        self.setFlags(self.GraphicsItemFlag.ItemIsMovable | self.GraphicsItemFlag.ItemIsSelectable
                      | self.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.refresh()

    # --- Daten ---
    def to_dict(self):
        return dict(kind=self.kind, x=self.x(), y=self.y(), z=self.zValue(), w=self.w, h=self.h,
                    rot=self.rot, **{"props": self.p.copy()})

    @classmethod
    def from_dict(cls, d):
        it = cls(d["kind"], d["w"], d["h"], d.get("rot", 0), **d["props"])
        it.setPos(d["x"], d["y"])
        it.setZValue(d.get("z", 0))
        return it

    def rect(self):
        return QRectF(self.x(), self.y(), self.w, self.h)

    # --- Fortlaufende Nummern ---
    def is_numbered(self):
        return 0 <= self.p.get("num", -1) < len(numbers(self.p.get("text", "")))

    def counted(self, add):
        """Text mit weitergezählter Nummer."""
        digits = {"ean13": 12, "ean8": 7}.get(self.p.get("type")) if self.kind == "barcode" else None
        return count_up(self.p["text"], self.p["num"], add, digits)

    def shrink_to(self, w, h, base, centered, others=()):
        """Schrift verkleinern, bis der Text in w × h passt (None = unbegrenzt) und others nicht überdeckt."""
        def fits():
            r = self.rect()
            return ((w is None or (r.left() >= -1 and r.right() <= w + 1))
                    and (h is None or (r.top() >= -1 and r.bottom() <= h + 1))
                    and not any(r.intersects(o.rect()) for o in others))
        while not fits() and self.p["size"] > 5:
            self.p["size"] = max(5, self.p["size"] * 0.96)
            self.set_text(self.p["text"], base, centered)

    def set_text(self, text, base, centered=(False, False)):
        """Text ersetzen; base ist das Rechteck, an dem sich die Ausrichtung orientiert."""
        self.p["text"] = text
        self.refresh()
        f = {"center": 0.5, "right": 1}.get(self.p.get("align"), 0)
        if self.rot in (180, 270):
            f = 1 - f  # Zeilenanfang liegt rechts bzw. unten
        fx, fy = (0, f) if self.rot % 180 else (f, 0)
        if centered[0]:
            fx = 0.5
        if centered[1]:
            fy = 0.5
        self.setPos(base.x() + (base.width() - self.w) * fx, base.y() + (base.height() - self.h) * fy)

    # --- Inhalt neu aufbauen ---
    def refresh(self):
        self.prepareGeometryChange()
        self.error = self.pending = ""
        self._cache = None
        try:
            getattr(self, "_build_" + self.kind)()
        except (BarcodeError, ValueError, segno.DataOverflowError) as e:
            self.error = str(e) or "Ungültiger Inhalt"
            if table.fields(self.p.get("text", "")):  # Inhalt kommt erst beim Seriendruck
                self.error, self.pending = "", self.p["text"]
        self.w, self.h = max(1, round(self.w)), max(1, round(self.h))
        self.update()

    def _inner(self):
        """Größe vor der Drehung."""
        return (self.h, self.w) if self.rot % 180 else (self.w, self.h)

    def _build_text(self):
        f = QFont(self.p["font"])
        f.setPixelSize(max(4, round(self.p["size"] * PT)))
        f.setBold(self.p["bold"])
        f.setItalic(self.p["italic"])
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        fm = QFontMetricsF(f)
        lines = self.p["text"].split("\n")
        widths = [fm.horizontalAdvance(l) for l in lines]
        w = max(widths + [10])
        path = QPainterPath()
        for i, (line, lw) in enumerate(zip(lines, widths)):
            x = {"left": 0, "center": (w - lw) / 2, "right": w - lw}[self.p["align"]]
            path.addText(x, fm.ascent() + i * fm.lineSpacing(), f, line)
        h = fm.height() + (len(lines) - 1) * fm.lineSpacing()
        self._cache = path
        self.w, self.h = (h, w) if self.rot % 180 else (w, h)

    def _build_image(self):
        if not self.p["data"]:
            raise ValueError("Kein Bild")
        with Image.open(io.BytesIO(base64.b64decode(self.p["data"]))) as im:
            im = im.convert("L")
        w, h = (max(1, round(v)) for v in self._inner())
        im = im.resize((w, h), Image.Resampling.LANCZOS)
        if self.p["dither"]:
            im = im.convert("1")
        else:
            t = self.p["threshold"]
            im = im.point(lambda v: 255 if v >= t else 0)
        self._cache = qimage_from_pil(im)

    def _build_qr(self):
        if not self.p["text"]:
            raise ValueError("QR-Code hat keinen Inhalt")
        self.w = self.h = min(self.w, self.h)
        m = [list(r) for r in segno.make(self.p["text"], error=self.p["ec"], micro=False).matrix]
        px = int(self.w // len(m))
        if px < 2:
            raise ValueError(f"QR-Code ist zu klein (mindestens {len(m) * 2 / DPMM:.0f} mm)")
        self._cache = (m, px)

    def _build_barcode(self):
        if not self.p["text"]:
            raise ValueError("Barcode hat keinen Inhalt")
        kw = {"add_checksum": False} if self.p["type"] == "code39" else {}
        code = barcode.get_barcode_class(self.p["type"])(self.p["text"], **kw)
        bars = code.build()[0]
        px = int(self._inner()[0] // len(bars))
        if px < 2:
            raise ValueError(f"Barcode ist zu schmal (mindestens {len(bars) * 2 / DPMM:.0f} mm)")
        self._cache = (bars, px, code.get_fullcode())

    def _build_rect(self):
        pass

    # --- Zeichnen ---
    def paint_content(self, p):
        w, h = self._inner()
        p.save()
        if self.rot:
            p.translate({90: QPointF(self.w, 0), 180: QPointF(self.w, self.h), 270: QPointF(0, self.h)}[self.rot])
            p.rotate(self.rot)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("black"))
        if self.error or self.pending:
            p.setPen(QPen(QColor("#c62828" if self.error else "#607d8b"), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(0, 0, w, h))
            f = QFont("DejaVu Sans")
            f.setPixelSize(26)
            p.setFont(f)
            p.drawText(QRectF(4, 4, w - 8, h - 8), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       self.error or f"{NAMES[self.kind]}: {self.pending}")
        elif self.kind == "text":
            p.drawPath(self._cache)
        elif self.kind == "image":
            p.drawImage(QRectF(0, 0, w, h), self._cache)
        elif self.kind == "qr":
            m, px = self._cache
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            o = int((w - px * len(m)) // 2)
            for y, row in enumerate(m):
                for x, v in enumerate(row):
                    if v:
                        p.drawRect(o + x * px, o + y * px, px, px)
        elif self.kind == "barcode":
            bars, px, text = self._cache
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            th = min(36, int(h * 0.3)) if self.p["show_text"] else 0
            o = int((w - px * len(bars)) // 2)
            for i, c in enumerate(bars):
                if c != "0":
                    p.drawRect(o + i * px, 0, px, int(h - th))
            if th:
                f = QFont("DejaVu Sans")
                f.setPixelSize(max(4, int(th * 0.8)))
                f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                fm, path = QFontMetricsF(f), QPainterPath()
                path.addText((w - fm.horizontalAdvance(text)) / 2, h - fm.descent(), f, text)
                p.drawPath(path)
        elif self.kind == "rect":
            s, r = min(self.p["stroke"], w / 2, h / 2), self.p["radius"]
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, w, h), r, r)
            if not self.p["filled"]:
                inner = QPainterPath()
                if w > 2 * s and h > 2 * s:
                    ri = max(0, r - s)
                    inner.addRoundedRect(QRectF(s, s, w - 2 * s, h - 2 * s), ri, ri)
                path = path.subtracted(inner)
            p.drawPath(path)
        p.restore()

    def boundingRect(self):
        return QRectF(-4, -4, self.w + HANDLE + 4, self.h + HANDLE + 4)

    def shape(self):
        path = QPainterPath()
        path.addRect(QRectF(-2, -2, self.w + 4, self.h + 4))
        if self.isSelected():
            path.addRect(self._handle())
        return path

    def _handle(self):
        return QRectF(self.w - HANDLE / 2, self.h - HANDLE / 2, HANDLE, HANDLE)

    def paint(self, p, option, widget=None):
        self.paint_content(p)
        if self.isSelected():
            pen = QPen(QColor("#1976d2"), 1.5, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(0, 0, self.w, self.h))
            p.fillRect(self._handle(), QColor("#1976d2"))

    # --- Maus ---
    def hoverMoveEvent(self, e):
        on = self.isSelected() and self._handle().contains(e.pos())
        self.setCursor(Qt.CursorShape.SizeFDiagCursor if on else Qt.CursorShape.SizeAllCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.isSelected() and self._handle().contains(e.pos()):
            self._resize = (e.scenePos(), self.w, self.h, self.p.get("size"))
            e.accept()
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if not self._resize:
            return super().mouseMoveEvent(e)
        start, w, h, size = self._resize
        d = e.scenePos() - start
        self.resize_to(w + d.x(), h + d.y(), (w, h, size))

    def mouseReleaseEvent(self, e):
        self._resize = None
        super().mouseReleaseEvent(e)

    def resize_to(self, w, h, ref=None):
        """Größe ändern; Text, Bild und QR-Code behalten ihr Seitenverhältnis."""
        w, h = max(4, w), max(4, h)
        w0, h0, size0 = ref or (self.w, self.h, self.p.get("size"))
        if self.kind in ("text", "image", "qr"):
            f = max(w / w0, h / h0)
            if self.kind == "text":
                self.p["size"] = min(800.0, max(4.0, round(size0 * f, 1)))
            else:
                self.w, self.h = w0 * f, h0 * f
        else:
            self.w, self.h = w, h
        self.refresh()
        self._notify()

    def rotate_to(self, rot):
        if (rot - self.rot) % 180:
            self.w, self.h = self.h, self.w
        self.rot = rot
        self.refresh()

    def _notify(self):
        if self.scene():
            self.scene().item_changed(self)

    def itemChange(self, change, value):
        C = self.GraphicsItemChange
        if change == C.ItemPositionChange and self.scene():
            x, y = round(value.x()), round(value.y())
            s = self.scene()
            if s.mouseGrabberItem() is self and len(s.selectedItems()) == 1:
                pw, ph = s.page_size()
                x = self._snap(x, self.w, None if s.auto_axis() == "x" else pw)
                y = self._snap(y, self.h, None if s.auto_axis() == "y" else ph)
            return QPointF(x, y)
        if change == C.ItemPositionHasChanged:
            self._notify()
        if change == C.ItemSelectedHasChanged:
            self.prepareGeometryChange()
        return super().itemChange(change, value)

    @staticmethod
    def _snap(v, size, page):
        """An Rändern und Mitte des Etiketts einrasten."""
        for target in [0] + ([] if page is None else [round((page - size) / 2), round(page - size)]):
            if abs(v - target) <= SNAP:
                return target
        return v


def render(items, w, h):
    """Objekte als 1-Bit-Bild rendern (Schwarz = 0)."""
    q = QImage(max(1, round(w)), max(1, round(h)), QImage.Format.Format_Grayscale8)
    q.fill(255)
    p = QPainter(q)
    p.setRenderHints(QPainter.RenderHint.Antialiasing)
    for it in sorted(items, key=lambda i: i.zValue()):
        p.save()
        p.translate(it.pos())
        it.paint_content(p)
        p.restore()
    p.end()
    return pil_from_qimage(q).point(lambda v: 255 if v >= 128 else 0).convert("1", dither=Image.Dither.NONE)
