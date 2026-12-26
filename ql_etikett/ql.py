"""Rasterprotokoll des Brother QL-700, Druckausgabe und Statusabfrage."""
import glob
import os
import re
import select
import struct
import subprocess
import time
from dataclasses import dataclass

from PIL import Image

from .labels import Label

HEAD_DOTS = 720
MIN_LINES, MAX_LINES = 150, 11811  # zulässige Länge auf Endlosband
RESET = b"\x00" * 200 + b"\x1b@"


class PrinterError(Exception):
    pass


def encode_job(images, label: Label, copies=1, cut="each") -> bytes:
    """Druckdaten für ein oder mehrere 1-Bit-Bilder (Schwarz = 0) in Druckrichtung.

    copies: Exemplare je Bild, direkt nacheinander.
    cut: "each" schneidet nach jedem Etikett, "end" nur am Schluss.
    """
    if isinstance(images, Image.Image):
        images = [images]
    pages = [page for img in images for page in [_raster(img, label)] * copies]
    out = bytearray(RESET)
    for n, (height, raster) in enumerate(pages):
        out += b"\x1biz" + struct.pack(
            "<BBBBLBB", 0x80 | 0x40 | 0x0E, 0x0A if label.continuous else 0x0B,
            label.width_mm, label.length_mm, height, 0 if n == 0 else 1, 0)
        out += b"\x1biM" + (b"\x40" if cut == "each" else b"\x00")
        if cut == "each":
            out += b"\x1biA\x01"
        out += b"\x1biK\x08"  # am Ende schneiden
        out += b"\x1bid" + struct.pack("<H", label.feed_margin)
        out += raster
        out += b"\x1a" if n == len(pages) - 1 else b"\x0c"
    return bytes(out)


def _raster(img, label):
    """(Zeilenzahl, Rasterbefehle) für ein Bild."""
    if img.mode != "1":
        raise ValueError("1-Bit-Bild erwartet")
    if img.width != label.printable[0]:
        raise ValueError(f"Bildbreite {img.width}, erwartet {label.printable[0]}")
    if label.continuous:
        if img.height > MAX_LINES:
            raise PrinterError("Das Etikett ist länger als 1 m. Das kann der QL-700 nicht drucken.")
    elif img.height != label.printable[1]:
        raise ValueError(f"Bildhöhe {img.height}, erwartet {label.printable[1]}")

    height = max(img.height, MIN_LINES) if label.continuous else img.height
    page = Image.new("1", (HEAD_DOTS, height), 1)
    page.paste(img, (HEAD_DOTS - img.width - label.offset_right, 0))
    # Der Druckkopf zählt von rechts nach links, gesetztes Bit = schwarz.
    bits = page.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes("raw", "1;I")
    row = HEAD_DOTS // 8
    return height, b"".join(b"g\x00" + bytes([row]) + bits[i:i + row] for i in range(0, len(bits), row))


# --- Ausgabe über CUPS ------------------------------------------------------

_ENV = {**os.environ, "LC_ALL": "C"}


def find_queue():
    """Name der CUPS-Warteschlange des QL-700 oder None."""
    try:
        out = subprocess.run(["lpstat", "-v"], capture_output=True, text=True, env=_ENV, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        m = re.match(r"device for (.+?): (\S+)", line)
        if m and re.search(r"QL-?700", m[2], re.I):
            return m[1]
    return None


def send(data: bytes, title="Etikett") -> str:
    """Schickt Rohdaten am Druckertreiber vorbei; liefert die Auftragsnummer."""
    queue = find_queue()
    if not queue:
        raise PrinterError("In CUPS ist kein QL-700 eingerichtet. Ist der Drucker eingeschaltet und angelegt?")
    try:
        r = subprocess.run(["lp", "-d", queue, "-o", "raw", "-t", title], input=data,
                           capture_output=True, env=_ENV, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PrinterError(f"Druckauftrag konnte nicht übergeben werden: {e}") from e
    if r.returncode:
        raise PrinterError(r.stderr.decode(errors="replace").strip() or "lp ist fehlgeschlagen")
    m = re.search(r"request id is (\S+)", r.stdout.decode(errors="replace"))
    return m[1] if m else queue


# --- Statusabfrage (optional, braucht Schreibrecht auf /dev/usb/lp*) ---------

_ERRORS = [
    ["Kein Etikett eingelegt", "Rolle ist zu Ende", "Schneidwerk klemmt", None, "Drucker ist beschäftigt",
     None, None, "Lüfterfehler"],
    ["Falsches oder leeres Etikett", "Puffer voll", "Übertragungsfehler", "Puffer voll", "Deckel ist offen",
     "Am Drucker abgebrochen", "Etikett wird nicht eingezogen", "Systemfehler"],
]


@dataclass
class Status:
    width_mm: int
    length_mm: int
    errors: list


def parse_status(raw: bytes) -> Status:
    if len(raw) < 32 or raw[:3] != b"\x80\x20B":
        raise PrinterError("Unverständliche Antwort vom Drucker")
    errors = [text for byte, texts in zip(raw[8:10], _ERRORS)
              for bit, text in enumerate(texts) if text and byte >> bit & 1]
    return Status(raw[10], raw[17], errors)


def _device():
    for path in sorted(glob.glob("/dev/usb/lp*")):
        base = f"/sys/class/usbmisc/{os.path.basename(path)}/device/../"
        try:
            ids = [open(base + f).read().strip() for f in ("idVendor", "idProduct")]
        except OSError:
            continue
        if ids == ["04f9", "2042"]:
            return path
    return None


def read_status(timeout=1.5):
    """Status des Druckers oder None, falls kein Zugriff möglich ist."""
    path = _device()
    if not path or not os.access(path, os.R_OK | os.W_OK):
        return None
    try:
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except OSError:
        return None  # z. B. gerade durch CUPS belegt
    try:
        os.write(fd, RESET + b"\x1biS")
        raw, end = b"", time.monotonic() + timeout
        while len(raw) < 32 and time.monotonic() < end:
            select.select([fd], [], [], 0.1)
            try:
                raw += os.read(fd, 32 - len(raw))
            except BlockingIOError:
                pass
            time.sleep(0.02)
        return parse_status(raw) if raw else None
    except OSError:
        return None
    finally:
        os.close(fd)
