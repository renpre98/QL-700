"""Versandmarken (PDF/Bild) für 62-mm-Endlosband umordnen.

Codes suchen → aufrecht drehen → Marke vom Beleg trennen → Text- und Barcodeteil
nebeneinander auf das Band legen, damit die Barcodes ihre Originalgröße behalten.
"""
from collections import deque
from dataclasses import dataclass, field

import numpy as np
import zxingcpp
from PIL import Image, ImageOps

from .design import LabelItem, image_to_b64, load_image, pdf_pages, trim
from .labels import BY_ID, DPMM

TAPE = BY_ID["62"]
HEIGHT = TAPE.printable[0]  # nutzbare Bandbreite in Druckpunkten
GAP = round(3 * DPMM)
MATRIX = ("DataMatrix", "QRCode", "MicroQRCode", "RMQRCode", "Aztec", "PDF417", "MaxiCode")


@dataclass
class Code:
    text: str
    box: tuple  # links, oben, rechts, unten
    rot: int  # Leserichtung im Uhrzeigersinn: 0, 90, 180, 270
    linear: bool = True

    @property
    def area(self):
        return (self.box[2] - self.box[0]) * (self.box[3] - self.box[1])


@dataclass
class Part:
    image: Image.Image
    w: float  # Zielgröße in Druckpunkten
    h: float
    codes: list = field(default_factory=list)


def _ink(img):
    return np.asarray(img.convert("L")) < 140


def _full_height(ink, box):
    """zxing meldet bei Strichcodes nur einige Zeilen; auf die ganze Strichhöhe erweitern."""
    l, t, r, b = box
    mid = (t + b) // 2
    ref = ink[mid, l:r]
    # Eine Zeile gehört dazu, solange fast alle Striche der Mitte dort noch vorhanden sind.
    same = (ink[:, l:r] & ref).sum(1) >= 0.85 * max(1, ref.sum())
    ok = same & ((ink[:, l:r] & ~ref).sum(1) <= 0.25 * max(1, (~ref).sum()))
    while t > 0 and ok[t - 1]:
        t -= 1
    while b < len(ok) and ok[b]:
        b += 1
    return l, t, r, b


def find_codes(img):
    ink = _ink(img)
    found, results, k = [], [], 1
    if max(img.size) > 4500:  # halbe Auflösung reicht meist und ist viel schneller
        k = 2
        results = zxingcpp.read_barcodes(img.convert("L").reduce(2))
    if not results:
        k = 1
        results = zxingcpp.read_barcodes(img.convert("L"))
    for r in results:
        p = r.position
        pts = [p.top_left, p.top_right, p.bottom_right, p.bottom_left]
        xs, ys = [q.x * k for q in pts], [q.y * k for q in pts]
        linear = not any(m.lower() in str(r.format).replace(" ", "").lower() for m in MATRIX)
        if linear and len(r.text) < 6:
            continue  # Fehllesung in Text oder Linien
        dx, dy = p.top_right.x - p.top_left.x, p.top_right.y - p.top_left.y
        rot = (0 if dx > 0 else 180) if abs(dx) >= abs(dy) else (90 if dy > 0 else 270)
        box = (max(0, min(xs)), max(0, min(ys)), min(img.width, max(xs) + 1), min(img.height, max(ys) + 1))
        if linear:
            if rot % 180:
                t, l, b, r_ = _full_height(ink.T, (box[1], box[0], box[3], box[2]))
                box = (l, t, r_, b)
            else:
                box = _full_height(ink, box)
        found.append(Code(r.text, tuple(int(v) for v in box), rot, linear))
    return found


def readable(img, expected):
    """Welche der erwarteten Codes sind im Druckbild nicht lesbar?"""
    seen = {r.text for r in zxingcpp.read_barcodes(ImageOps.expand(img.convert("L"), 60, 255))}
    return [c for c in expected if c not in seen]


# --- Bereich der Marke finden ------------------------------------------------

def _union(boxes):
    b = list(zip(*boxes))
    return min(b[0]), min(b[1]), max(b[2]), max(b[3])


def _contains(outer, inner, tol):
    return (outer[0] <= inner[0] + tol and outer[1] <= inner[1] + tol
            and outer[2] >= inner[2] - tol and outer[3] >= inner[3] - tol)


def _components(mask):
    """Umschließende Rechtecke zusammenhängender Flächen."""
    todo, boxes = mask.copy(), []
    h, w = mask.shape
    for y, x in zip(*np.nonzero(mask)):
        if not todo[y, x]:
            continue
        todo[y, x] = False
        q = deque([(y, x)])
        t = b = y
        l = r = x
        while q:
            cy, cx = q.popleft()
            t, b, l, r = min(t, cy), max(b, cy), min(l, cx), max(r, cx)
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < h and 0 <= nx < w and todo[ny, nx]:
                    todo[ny, nx] = False
                    q.append((ny, nx))
        boxes.append((int(l), int(t), int(r) + 1, int(b) + 1))
    return boxes


def _runs(flags):
    """Abschnitte [a, b), in denen flags wahr ist."""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], np.asarray(flags, int), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def find_region(img, codes, mm):
    """Rechteck der eigentlichen Marke auf der Seite."""
    ink = _ink(img)
    need = _union([c.box for c in codes])
    # 1. Rahmen, auch gestrichelt, der alle Codes umschließt
    s = max(1, round(mm / 2))
    h, w = ink.shape[0] // s * s, ink.shape[1] // s * s
    small = ink[:h, :w].reshape(h // s, s, w // s, s).any((1, 3))
    wide = small.copy()
    for ax in (0, 1):
        for d in (-1, 1):
            wide |= np.roll(small, d, ax)
    frames = []
    for b in _components(wide):
        b = tuple(v * s for v in b)
        size = (b[2] - b[0]) * (b[3] - b[1])
        if _contains(b, need, 2 * mm) and size > 1.5 * (need[2] - need[0]) * (need[3] - need[1]):
            frames.append((size, b))
    if frames:
        b = min(frames)[1]
        return max(0, b[0]), max(0, b[1]), min(img.width, b[2] + s), min(img.height, b[3] + s)
    # 2. A4-Seite mit Marke auf einer Hälfte: am Weißraum vor der Schnittlinie trennen
    long_ax = 0 if img.height >= img.width else 1
    n = img.size[1 - long_ax]
    if n > 250 * mm:
        lo, hi = need[1 - long_ax], need[3 - long_ax]
        gaps = [g for g in _runs(~ink.any(1 - long_ax)) if g[1] - g[0] >= 3 * mm]
        cut = None
        if hi < 0.55 * n:
            c = [g for g in gaps if g[0] >= hi and 0.38 * n <= (g[0] + g[1]) / 2 <= 0.56 * n]
            cut = (0, c[0][0] + 1) if c else None
        elif lo > 0.45 * n:
            c = [g for g in gaps if g[1] <= lo and 0.44 * n <= (g[0] + g[1]) / 2 <= 0.62 * n]
            cut = (c[-1][1] - 1, n) if c else None
        if cut:
            return (0, cut[0], img.width, cut[1]) if long_ax == 0 else (cut[0], 0, cut[1], img.height)
    return 0, 0, img.width, img.height


# --- Umordnen ----------------------------------------------------------------

def _tight(img):
    """Auf das zuschneiden, was tatsächlich gedruckt wird (blasse Rahmen zählen nicht)."""
    box = img.convert("L").point(lambda v: 255 if v < 160 else 0).getbbox()
    return img.crop(box) if box else None


def _erase_lines(a, codes):
    """Rahmenlinien löschen, die neben den Codes über (fast) die ganze Breite oder Höhe laufen."""
    ink = a < 140
    used_w, used_h = max(1, ink.any(0).sum()), max(1, ink.any(1).sum())
    cols, rows = ink.sum(0) > 0.8 * used_h, ink.sum(1) > 0.8 * used_w
    for l, t, r, b in codes:
        cols[l:r] = False
        rows[t:b] = False
    for i, j in _runs(cols):
        a[:, max(0, i - 2):j + 2] = 255  # auch die grauen Kanten der Linie
    for i, j in _runs(rows):
        a[max(0, i - 2):j + 2, :] = 255


def _dots(img, mm):
    return img.width / mm * DPMM, img.height / mm * DPMM


def _fit(img, mm, codes=()):
    """Verkleinern, bis es auf das Band passt."""
    w, h = _dots(img, mm)
    f = min(1, HEIGHT / h)
    return Part(img, w * f, h * f, list(codes))


def _fit_bars(img, mm, codes):
    """Kürzere Striche stören nicht, schmalere schon: zuerst nur die Höhe stauchen."""
    img = ImageOps.expand(img, (round(3 * mm), 0), 255)  # Ruhezone für den Scanner
    w, h = _dots(img, mm)
    f = min(1, HEIGHT / h)
    return Part(img, w * (1 if f >= 0.75 else f / 0.75), h * f, list(codes))


def _lengthwise(img, turned):
    """Lange Seite in Bandrichtung, möglichst so, wie es auf der Seite stand."""
    if img.width >= img.height:
        return img
    return img.rotate(-turned if turned % 180 else 90, expand=True)


def _whole(img, mm, codes, turned):
    img = _tight(img)
    return [_fit(_lengthwise(img, turned), mm, codes)] if img else []


def _caption(ink, code, mm):
    """Code samt der Klarschriftzeile direkt darunter (in Leserichtung)."""
    l, t, r, b = code.box
    rows = ink[b:b + round(7 * mm), l:r].any(1)
    for i, j in _runs(rows):
        if i <= 2 * mm and j < len(rows):
            b += j
        break
    return l, t, r, b


def _extract(img, codes, mm, turned):
    """Alle Codes in Originalgröße ausschneiden, der Rest wird verkleinert davorgesetzt."""
    a = np.array(img.convert("L"))
    cut = []
    for text in dict.fromkeys(c.text for c in codes):
        same = [c for c in codes if c.text == text]
        best = max(same, key=lambda c: c.area)
        for c in same:
            # In ein aufrechtes Koordinatensystem des Codes wechseln (np.rot90 dreht wie PIL).
            view = np.rot90(a, c.rot // 90)
            h, w = a.shape
            l, t, r, b = c.box
            box = {0: (l, t, r, b), 90: (t, w - r, b, w - l),
                   180: (w - r, h - b, w - l, h - t), 270: (h - b, l, h - t, r)}[c.rot]
            l, t, r, b = _caption(view < 140, Code(text, box, 0), mm)
            if c is best:
                cut.append((text, Image.fromarray(view[t:b, l:r].copy())))
            view[max(0, t - 2):b + 2, max(0, l - 2):r + 2] = 255  # Ansicht: löscht auch in a
    rest = _tight(Image.fromarray(a))
    parts = [_fit(_lengthwise(rest, turned), mm)] if rest else []
    # Codes übereinander stapeln, solange die Bandbreite reicht.
    gap, limit = round(3 * mm), HEIGHT / DPMM * mm * 1.25
    columns = []
    for text, im in cut:
        if columns and sum(i.height + gap for _, i in columns[-1]) + im.height <= limit:
            columns[-1].append((text, im))
        else:
            columns.append([(text, im)])
    for col in columns:
        sheet = Image.new("L", (max(i.width for _, i in col), sum(i.height + gap for _, i in col) - gap), 255)
        y = 0
        for _, i in col:
            sheet.paste(i, (0, y))
            y += i.height + gap
        parts.append(_fit_bars(sheet, mm, [t for t, _ in col]))
    return parts


def _erase_side(a, code, body, mm):
    """Wiederholten Code am Seitenrand löschen, samt Beschriftung bis zur nächsten Lücke."""
    left = code.box[2] <= body[0]
    v = a if left else a[:, ::-1]
    edge = code.box[2] if left else a.shape[1] - code.box[0]
    stop = (body[0] if left else a.shape[1] - body[2]) - round(2 * mm)
    end = min(edge + round(mm), max(edge, stop))
    free = ~(v[:, end:max(end, min(edge + round(8 * mm), stop))] < 140).any(0)
    for i, j in _runs(free):
        if j - i >= 0.5 * mm:
            end += i
            break
    v[:, :end] = 255


def arrange(img, codes, mm, turned=0):
    """Teile von links nach rechts; img steht aufrecht und enthält nur die Marke."""
    texts = list(dict.fromkeys(c.text for c in codes))
    whole = _whole(img, mm, texts, turned)
    if not whole or not codes:
        return whole
    tight = _tight(img)
    if min(_dots(tight, mm)) <= HEIGHT * 1.1:
        return whole

    main = [c for c in codes if c.rot == 0 and c.linear]
    side = [c for c in codes if c not in main]
    known = {c.text for c in main}
    if not main or any(c.text not in known for c in side):
        return _extract(img, codes, mm, turned)
    a = np.array(img.convert("L"))
    body = _union([c.box for c in main])
    for c in side:
        if c.box[2] > body[0] and c.box[0] < body[2]:
            return _extract(img, codes, mm, turned)
        _erase_side(a, c, body, mm)

    # Unterste Codegruppe; darüber an einer freien Zeile trennen.
    group = sorted(main, key=lambda c: -c.box[3])
    top = group[0].box[1]
    for c in group[1:]:
        if top - c.box[3] < 20 * mm:
            top = min(top, c.box[1])
    if any(c.box[1] < top for c in main):
        return _extract(img, codes, mm, turned)  # weitere Codes würden im Textteil zu klein
    cut = top - 1
    limit = max(0, top - round(7 * mm))
    inner = (a[limit:top, body[0]:body[2]] < 140).any(1)
    for i, j in reversed(_runs(~inner)):
        if j - i >= 0.4 * mm:
            cut = limit + (i + j) // 2
            if top - (limit + j) > 1.5 * mm:  # Überschrift des Codes ist eingeschlossen
                break

    upper, lower = a[:cut].copy(), a[cut:].copy()
    _erase_lines(upper, [])
    _erase_lines(lower, [(c.box[0], max(0, c.box[1] - cut), c.box[2], c.box[3] - cut) for c in main])
    up, low = _tight(Image.fromarray(upper)), _tight(Image.fromarray(lower))
    return ([_fit(up, mm)] if up else []) + [_fit_bars(low, mm, texts)]


# --- Ablauf ------------------------------------------------------------------

class Shipment:
    """Eine Seite mit Versandmarke. page ist aufrecht gedreht, region änderbar."""

    def __init__(self, path, page=1):
        pdf = str(path).lower().endswith(".pdf")
        img = load_image(path, page, crop=False)
        if not pdf and max(img.size) < 2500:  # Bildschirmgrafik, z. B. GIF von Amazon
            f = -(-2500 // max(img.size))
            img = img.resize((img.width * f, img.height * f), Image.Resampling.LANCZOS)
        self.mm = 600 / 25.4 if pdf else max(trim(img).size) / 160  # Bilder: Marke ist etwa 160 mm lang
        codes = find_codes(img)
        self.turned = 0
        if codes:
            weight = {}
            for c in codes:
                weight[c.rot] = weight.get(c.rot, 0) + c.area
            rot = max(weight, key=weight.get)
            if rot:
                self.turned = rot
                img = img.rotate(rot, expand=True)  # PIL dreht gegen den Uhrzeigersinn
                codes = find_codes(img)
        self.page, self.codes = img, codes
        self.region = find_region(img, codes, self.mm) if codes else (0, 0) + img.size

    def parts(self):
        l, t, r, b = self.region
        inside = [Code(c.text, (c.box[0] - l, c.box[1] - t, c.box[2] - l, c.box[3] - t), c.rot, c.linear)
                  for c in self.codes if _contains(self.region, c.box, self.mm)]
        return arrange(self.page.crop(self.region), inside, self.mm, self.turned)


def to_items(parts):
    """Teile als nebeneinanderliegende Bildobjekte für ein quer bedrucktes 62-mm-Band."""
    items, x = [], 0
    for n, p in enumerate(parts):
        it = LabelItem("image", round(p.w), min(HEIGHT, round(p.h)), data=image_to_b64(p.image), dither=False,
                       threshold=128 if p.codes else 160, codes=p.codes)
        it.setPos(x, (HEIGHT - it.h) // 2)
        it.setZValue(n + 1)
        items.append(it)
        x += it.w + GAP
    return items


def candidate_pages(path, limit=20):
    """Seiten eines PDFs, auf denen Codes stehen."""
    if not str(path).lower().endswith(".pdf"):
        return [1]
    count = pdf_pages(path)
    if count == 1:
        return [1]
    return [n for n in range(1, min(limit, count) + 1)
            if find_codes(load_image(path, n, crop=False, dpi=300))]
