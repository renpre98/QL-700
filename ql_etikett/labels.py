"""Brother-DK-Etiketten für den QL-700. Alle Punktmaße bei 300 dpi.

Maße übernommen aus brother_ql (GPL-3.0), https://github.com/pklaus/brother_ql
"""
from dataclasses import dataclass

DPMM = 300 / 25.4  # Druckpunkte pro Millimeter


@dataclass(frozen=True)
class Label:
    id: str
    name: str
    width_mm: int
    length_mm: int  # 0 = Endlosband
    total: tuple  # Papiergröße in Punkten (Breite, Länge)
    printable: tuple  # bedruckbare Fläche in Punkten (Breite, Länge)
    offset_right: int  # Abstand der Druckfläche vom rechten Druckkopfrand
    feed_margin: int = 0
    round: bool = False

    @property
    def continuous(self):
        return self.length_mm == 0

    @property
    def wider_than_long(self):
        """Etikett liegt quer auf der Rolle, z. B. 62 × 29 mm."""
        return self.length_mm and self.width_mm > self.length_mm


def _tape(mm, total, printable, offset):
    return Label(str(mm), f"Endlosband {mm} mm", mm, 0, (total, 0), (printable, 0), offset, 35)


LABELS = [
    _tape(12, 142, 106, 29),
    _tape(29, 342, 306, 6),
    _tape(38, 449, 413, 12),
    _tape(50, 590, 554, 12),
    _tape(54, 636, 590, 0),
    _tape(62, 732, 696, 12),
    Label("17x54", "Etikett 17 × 54 mm", 17, 54, (201, 636), (165, 566), 0),
    Label("17x87", "Etikett 17 × 87 mm", 17, 87, (201, 1026), (165, 956), 0),
    Label("23x23", "Etikett 23 × 23 mm", 23, 23, (272, 272), (202, 202), 42),
    Label("29x42", "Etikett 29 × 42 mm", 29, 42, (342, 495), (306, 425), 6),
    Label("29x90", "Etikett 29 × 90 mm", 29, 90, (342, 1061), (306, 991), 6),
    Label("38x90", "Etikett 38 × 90 mm", 38, 90, (449, 1061), (413, 991), 12),
    Label("39x48", "Etikett 39 × 48 mm", 39, 48, (461, 565), (425, 495), 6),
    Label("52x29", "Etikett 52 × 29 mm", 52, 29, (614, 341), (578, 271), 0),
    Label("60x86", "Etikett 60 × 86 mm", 60, 87, (708, 1024), (672, 954), 18),
    Label("62x29", "Etikett 62 × 29 mm", 62, 29, (732, 341), (696, 271), 12),
    Label("62x100", "Etikett 62 × 100 mm", 62, 100, (732, 1179), (696, 1109), 12),
    Label("d12", "Rund Ø 12 mm", 12, 12, (142, 142), (94, 94), 113, 35, True),
    Label("d24", "Rund Ø 24 mm", 24, 24, (284, 284), (236, 236), 42, 0, True),
    Label("d58", "Rund Ø 58 mm", 58, 58, (688, 688), (618, 618), 51, 0, True),
]
BY_ID = {l.id: l for l in LABELS}


def find_by_media(width_mm, length_mm):
    """Etikett zu den Maßen aus der Statusmeldung des Druckers."""
    for l in LABELS:
        if (l.width_mm, l.length_mm) == (width_mm, length_mm):
            return l
    return None
