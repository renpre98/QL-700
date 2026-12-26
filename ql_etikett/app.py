"""Bedienoberfläche."""
import json
import sys
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import (
    QLibraryInfo, QLocale, QMimeData, QRectF, QSettings, Qt, QTimer, QTranslator, pyqtSignal,
)
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFontComboBox, QFormLayout, QGraphicsScene, QGraphicsView, QGroupBox, QHBoxLayout, QInputDialog,
    QLabel, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout, QWidget,
)

from . import ql, shipping, table
from .design import LabelItem, NAMES, image_to_b64, load_image, numbers, pdf_pages, pil_from_qimage, qimage_from_pil, render
from .labels import BY_ID, DPMM, LABELS, find_by_media

MIME = "application/x-ql-etikett-items"
FILTER = "Etikett (*.ptl)"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".pdf")
TABLE_PATTERN = " ".join("*" + e for e in table.EXTENSIONS)
PATTERN = " ".join("*" + e for e in IMAGE_EXT)
MIN_AUTO = ql.MIN_LINES
MAX_LABELS = 500  # je Druckauftrag


class LabelScene(QGraphicsScene):
    """Koordinaten: (0, 0) ist die linke obere Ecke der bedruckbaren Fläche."""
    edited = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.label = BY_ID["62"]
        self.landscape = True
        self.auto = True
        self.length_mm = 60.0
        self.overlaps = []  # beim Ausfüllen entstandene Überdeckungen
        self.table = None  # geladene Liste
        self.table_ref = None  # Verweis darauf, wird mitgespeichert
        self.setItemIndexMethod(self.ItemIndexMethod.NoIndex)

    def label_items(self):
        return [i for i in self.items(Qt.SortOrder.AscendingOrder) if isinstance(i, LabelItem)]

    def auto_axis(self):
        if self.label.continuous and self.auto:
            return "x" if self.landscape else "y"
        return None

    def length(self):
        """Bedruckte Länge in Druckpunkten (in Bandrichtung)."""
        if not self.label.continuous:
            return self.label.printable[1]
        if self.auto:
            ends = [i.rect().right() if self.landscape else i.rect().bottom() for i in self.label_items()]
            return min(ql.MAX_LINES, max([MIN_AUTO] + [round(e) for e in ends]))
        margins = 2 * self.label.feed_margin
        return min(ql.MAX_LINES, max(MIN_AUTO, round(self.length_mm * DPMM) - margins))

    def page_size(self):
        w, l = self.label.printable[0], self.length()
        return (l, w) if self.landscape else (w, l)

    def paper_rect(self):
        lab = self.label
        side = (lab.total[0] - lab.printable[0]) / 2
        end = lab.feed_margin if lab.continuous else (lab.total[1] - lab.printable[1]) / 2
        w, h = self.page_size()
        mx, my = (end, side) if self.landscape else (side, end)
        return QRectF(-mx, -my, w + 2 * mx, h + 2 * my)

    def item_changed(self, _item):
        self.edited.emit()
        self.update()

    def drawBackground(self, p, rect):
        p.fillRect(rect, QColor("#7d8590"))
        paper, page = self.paper_rect(), QRectF(0, 0, *self.page_size())
        pen = QPen(QColor("#9aa7b5"), 1, Qt.PenStyle.DotLine)
        pen.setCosmetic(True)
        p.setPen(Qt.PenStyle.NoPen)
        if self.label.round:
            p.setBrush(QColor("#e8eaed"))
            p.drawEllipse(paper)
            p.setBrush(QColor("white"))
            p.setPen(pen)
            p.drawEllipse(page)
        else:
            p.setBrush(QColor("#e8eaed"))
            p.drawRoundedRect(paper, 12, 12)
            p.setBrush(QColor("white"))
            p.setPen(pen)
            p.drawRect(page)

    def fields(self):
        return list(dict.fromkeys(f for i in self.label_items() for f in table.fields(i.p.get("text", ""))))

    def is_merge(self):
        """Werden Spalten der geladenen Liste verwendet?"""
        known = [h.lower() for h in self.table.headers] if self.table else []
        return any(f.lower() in known for f in self.fields())

    def merge_problems(self):
        """Wie problems(), aber für die Vorlage; die Inhalte prüft der Druckdialog je Zeile."""
        known = [h.lower() for h in self.table.headers]
        errors = [f"{NAMES[i.kind]}: {i.error}" for i in self.label_items() if i.error]
        return errors, [f"Die Spalte {{{f}}} gibt es in der Liste nicht." for f in self.fields()
                        if f.lower() not in known]

    def problems(self):
        """Gründe, die gegen das Drucken sprechen: (Fehler, Hinweise)."""
        errors, hints = [], list(self.overlaps)
        page = QRectF(0, 0, *self.page_size())
        for i in self.label_items():
            if i.error:
                errors.append(f"{NAMES[i.kind]}: {i.error}")
            elif i.pending:
                errors.append(f"{NAMES[i.kind]}: Für {i.pending} fehlt eine passende Liste.")
            elif not page.contains(i.rect()):
                hints.append(f"{NAMES[i.kind]} ragt über den bedruckbaren Bereich hinaus und wird abgeschnitten.")
        if not self.label_items():
            errors.append("Das Etikett ist leer.")
        codes = [c for i in self.label_items() for c in i.p.get("codes", [])]
        if codes and not errors:
            bad = shipping.readable(render(self.label_items(), *self.page_size()), codes)
            hints += [f"⚠ Der Code {c} ist im Druckbild nicht lesbar." for c in bad]
        return errors, list(dict.fromkeys(hints))

    def render_print(self):
        """1-Bit-Bild in Druckrichtung."""
        img = render(self.label_items(), *self.page_size())
        return img.transpose(Image.Transpose.ROTATE_90) if self.landscape else img

    # --- Fortlaufende Nummern ---
    def is_numbered(self):
        return any(i.is_numbered() for i in self.label_items())

    def count(self, add, row=None):
        """Alle Nummern um add weiterzählen und Platzhalter mit einer Listenzeile füllen."""
        w, h = self.page_size()
        axis = self.auto_axis()
        items = self.label_items()
        # Nachbarn, die in der Vorlage frei stehen, sollen auch ausgefüllt frei bleiben.
        free = {i: [o for o in items if o is not i and o.kind != "rect" and not o.rect().intersects(i.rect())]
                for i in items}
        for i in items:
            old = i.p.get("text", "")
            new = i.counted(add) if i.is_numbered() else old
            merged = row is not None and bool(table.fields(new))
            if merged:
                new = table.fill(new, row)
            if new != old:
                r = i.rect()
                # Was mittig auf dem Etikett steht, bleibt mittig.
                centered = (axis != "x" and abs(r.center().x() - w / 2) <= 1,
                            axis != "y" and abs(r.center().y() - h / 2) <= 1)
                i.set_text(new, r, centered)
                if merged and i.kind == "text" and i.p["shrink"]:
                    i.shrink_to(None if axis == "x" else w, None if axis == "y" else h, r, centered, free[i])
        self.overlaps = list(dict.fromkeys(
            f"{NAMES[i.kind]} überdeckt {NAMES[o.kind]}." for i in items for o in free[i]
            if i.kind == "text" and i.rect().intersects(o.rect())))

    def series(self, count, step, first=0, rows=None):
        """Kopien mit fortlaufenden Nummern und Listenzeilen; das Original bleibt unverändert."""
        state = self.to_dict()
        for n in range(first, count):
            copy = LabelScene()
            copy.load_dict(state)
            copy.count(n * step, rows[n] if rows else None)
            yield copy

    # --- Speichern ---
    def to_dict(self):
        return dict(version=1, label=self.label.id, landscape=self.landscape, auto=self.auto,
                    length_mm=self.length_mm, table=self.table_ref, items=[i.to_dict() for i in self.label_items()])

    def load_dict(self, d):
        items = [LabelItem.from_dict(i) for i in d["items"]]  # erst prüfen, dann ersetzen
        label = BY_ID[d["label"]]
        self.clear()
        self.label, self.landscape = label, d["landscape"]
        self.auto, self.length_mm = d["auto"], d["length_mm"]
        self.table_ref = d.get("table")
        for i in items:
            self.addItem(i)


class View(QGraphicsView):
    dropped = pyqtSignal(str)

    def __init__(self, scene):
        super().__init__(scene)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(self.DragMode.RubberBandDrag)
        self.setViewportUpdateMode(self.ViewportUpdateMode.FullViewportUpdate)
        self.setAcceptDrops(True)

    def fit(self):
        r = self.scene().paper_rect()
        m = max(30, r.height() * 0.08)
        r = r.adjusted(-m, -m, m, m)
        self.scene().setSceneRect(r)
        self.fitInView(r, Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        self.fit()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
            self.scale(f, f)
        else:
            super().wheelEvent(e)

    @staticmethod
    def _files(mime):
        return [u.toLocalFile() for u in mime.urls() if u.toLocalFile().lower().endswith(
            IMAGE_EXT + table.EXTENSIONS + (".ptl",))]

    def dragEnterEvent(self, e):
        if self._files(e.mimeData()):
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e):
        for f in self._files(e.mimeData()):
            self.dropped.emit(f)
        e.acceptProposedAction()


class PrintDialog(QDialog):
    def __init__(self, parent, scene, hints):
        super().__init__(parent)
        self.setWindowTitle("Etikett drucken")
        self.scene, self.hints, self.images = scene, hints, []
        self.numbered, self.merge = scene.is_numbered(), scene.is_merge()
        self.list = None
        self.pic = pic = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        pic.setStyleSheet("background: #7d8590; padding: 12px;")
        pic.setFixedSize(664, 320)
        self.shown = QSpinBox(minimum=1, maximum=1, prefix="Etikett ")
        self.shown.valueChanged.connect(self._preview)
        self.count = QSpinBox(minimum=1, maximum=MAX_LABELS, value=1)
        self.step = QSpinBox(minimum=1, maximum=1000)
        self.go_on = QCheckBox("Danach im Etikett weiterzählen")
        self.range = QLabel(wordWrap=True)
        if self.merge:
            self._build_list()
        self.count.valueChanged.connect(self._series_changed)
        self.step.valueChanged.connect(self._series_changed)

        paper = scene.paper_rect()
        size = f"{paper.width() / DPMM:.0f} × {paper.height() / DPMM:.0f} mm"
        self.copies = QSpinBox(minimum=1, maximum=200)
        self.cut = QComboBox()
        self.cut.addItem("Nach jedem Etikett", "each")
        self.cut.addItem("Nur am Ende", "end")
        self.status = QLabel(wordWrap=True)

        form = QFormLayout()
        form.addRow("Etikett:", QLabel(f"{scene.label.name} ({size})"))
        form.addRow("Drucker:", self.status)
        if hints:
            form.addRow("Hinweis:", QLabel("\n".join(hints), wordWrap=True))
        if self.numbered or self.merge:
            form.addRow("Vorschau:", self.shown)
        if self.merge:
            form.addRow("Zeilen:", self.list_box)
        if self.numbered:
            if not self.merge:
                self.count.setValue(10)
                form.addRow("Fortlaufend:", self.count)
            form.addRow("Schrittweite:", self.step)
            form.addRow("Nummern:", self.range)
            form.addRow("", self.go_on)
        form.addRow("Je Zeile:" if self.merge else "Je Nummer:" if self.numbered else "Anzahl:", self.copies)
        form.addRow("Schneiden:", self.cut)
        box = QDialogButtonBox()
        box.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        ok = self.ok = box.addButton("Drucken", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setIcon(QIcon.fromTheme("document-print"))
        ok.setDefault(True)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(pic)
        lay.addLayout(form)
        lay.addWidget(box)
        self._series_changed()
        self._check()

    def _build_list(self):
        """Tabelle mit ankreuzbaren Zeilen."""
        t = self.scene.table
        self.list = QTableWidget(len(t.rows), len(t.headers))
        self.list.setHorizontalHeaderLabels(t.headers)
        self.list.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.list.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.list.setFixedHeight(170)
        for r, row in enumerate(t.rows):
            for c, h in enumerate(t.headers):
                cell = QTableWidgetItem(row[h].replace("\n", " "))
                if c == 0:
                    cell.setFlags(cell.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    cell.setCheckState(Qt.CheckState.Checked if r < MAX_LABELS else Qt.CheckState.Unchecked)
                self.list.setItem(r, c, cell)
        self.list.itemChanged.connect(self._series_changed)
        self.list.currentCellChanged.connect(self._show_row)
        self.list_info = QLabel()
        self.list_box = QWidget()
        lay = QVBoxLayout(self.list_box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.list)
        line = QHBoxLayout()
        line.addWidget(self.list_info, 1)
        for text, on in (("Alle", True), ("Keine", False)):
            b = QPushButton(text, autoDefault=False)
            b.clicked.connect(lambda _=False, v=on: self._check_all(v))
            line.addWidget(b)
        lay.addLayout(line)

    def _check_all(self, on):
        self.list.blockSignals(True)
        for r in range(self.list.rowCount()):
            self.list.item(r, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self._series_changed()

    def _checked(self):
        return [r for r in range(self.list.rowCount())
                if self.list.item(r, 0).checkState() == Qt.CheckState.Checked]

    def _show_row(self, row, *_):
        """Angeklickte Zeile in der Vorschau zeigen."""
        checked = self._checked()
        if row in checked:
            self.shown.setValue(checked.index(row) + 1)

    def _rows(self):
        return [self.scene.table.rows[r] for r in self._checked()] if self.merge else None

    def _total(self):
        return len(self._checked()) if self.merge else self.count.value()

    def _series_changed(self, *_):
        n = self._total()
        if self.merge:
            self.list_info.setText(f"{n} von {self.list.rowCount()} ausgewählt"
                                   + (f", höchstens {MAX_LABELS} je Auftrag" if n > MAX_LABELS else ""))
            self.ok.setEnabled(0 < n <= MAX_LABELS)
            if not n:
                self.pic.clear()
                return
        self.copies.setMaximum(max(1, min(200, MAX_LABELS // n)))
        self.shown.setMaximum(n)
        self.shown.setSuffix(f" von {n}")
        if self.numbered:
            rows = []
            for i in self.scene.label_items():
                if i.is_numbered():
                    first, last = (i.counted(k * self.step.value()).replace("\n", " ") for k in (0, n - 1))
                    rows.append(first if n == 1 else f"{first}  bis  {last}")
            self.range.setText("\n".join(dict.fromkeys(rows)))
        self._preview()

    def _preview(self, *_):
        n = self.shown.value()
        rows = self._rows()
        if rows is not None and not rows:
            return
        scene = next(self.scene.series(n, self.step.value(), n - 1, rows))
        img = scene.render_print()
        if scene.landscape:
            img = img.transpose(Image.Transpose.ROTATE_270)
        self.pic.setPixmap(QPixmap.fromImage(qimage_from_pil(img)).scaled(
            640, 296, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def accept(self):
        """Alle Etiketten erzeugen und prüfen, bevor etwas gedruckt wird."""
        images, errors, hints = [], [], []
        rows = self._rows()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for n, scene in enumerate(
                    self.scene.series(self._total(), self.step.value(), rows=rows), 1):
                e, h = scene.problems()
                name = f"Etikett {n}"
                if rows:
                    name += f" ({next((v for v in rows[n - 1].values() if v), '')[:30]})"
                errors += [f"{name}: {t}" for t in e]
                hints += [f"{name}: {t}" for t in h if t not in self.hints]
                images.append(scene.render_print())
        finally:
            QApplication.restoreOverrideCursor()

        def short(lines):
            return "\n".join(lines[:8] + ([f"… und {len(lines) - 8} weitere"] if len(lines) > 8 else []))

        if errors:
            QMessageBox.warning(self, "Drucken", "So kann nicht gedruckt werden:\n\n" + short(errors))
            return
        if hints:
            box = QMessageBox(QMessageBox.Icon.Warning, "Drucken", short(hints), parent=self)
            go = box.addButton("Trotzdem drucken", QMessageBox.ButtonRole.AcceptRole)
            back = box.addButton("Zurück", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(back)
            box.exec()
            if box.clickedButton() is not go:
                return
        self.images, self.total = images, self._total()
        super().accept()

    def _check(self):
        queue = ql.find_queue()
        if not queue:
            self.status.setText("Kein QL-700 in CUPS gefunden")
            return
        try:
            st = ql.read_status()
        except ql.PrinterError as e:
            self.status.setText(str(e))
            return
        lab = self.scene.label
        if st is None:
            self.status.setText(f"{queue}. Bitte prüfen, ob die passende Rolle eingelegt ist: {lab.name}")
        elif st.errors:
            self.status.setText("⚠ " + ", ".join(st.errors))
        elif (st.width_mm, st.length_mm) != (lab.width_mm, lab.length_mm):
            found = find_by_media(st.width_mm, st.length_mm)
            name = found.name if found else f"{st.width_mm} × {st.length_mm} mm"
            self.status.setText(f"⚠ Eingelegt ist: {name}. Der Drucker wird das Etikett ablehnen.")
        else:
            self.status.setText("Bereit, passende Rolle eingelegt")

    def job(self):
        return ql.encode_job(self.images, self.scene.label, self.copies.value(), self.cut.currentData())


class PageView(QWidget):
    """Zeigt die Seite; mit der Maus lässt sich der Bereich der Marke neu aufziehen."""
    selected = pyqtSignal(tuple)

    def __init__(self, page, region):
        super().__init__()
        self.setMinimumSize(380, 480)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.size_ = page.size
        small = page.copy()
        small.thumbnail((1200, 1200))
        self.pix = QPixmap.fromImage(qimage_from_pil(small))
        self.region, self.start = region, None

    def _view(self):
        f = min(self.width() / self.size_[0], self.height() / self.size_[1])
        return f, (self.width() - self.size_[0] * f) / 2, (self.height() - self.size_[1] * f) / 2

    def _page(self, pos):
        f, ox, oy = self._view()
        return (min(self.size_[0], max(0, round((pos.x() - ox) / f))),
                min(self.size_[1], max(0, round((pos.y() - oy) / f))))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        f, ox, oy = self._view()
        page = QRectF(ox, oy, self.size_[0] * f, self.size_[1] * f)
        p.drawPixmap(page, self.pix, QRectF(self.pix.rect()))
        l, t, r, b = self.region
        box = QRectF(ox + l * f, oy + t * f, (r - l) * f, (b - t) * f)
        shade = QPainterPath()
        shade.addRect(page)
        hole = QPainterPath()
        hole.addRect(box)
        p.fillPath(shade.subtracted(hole), QColor(60, 70, 80, 130))
        p.setPen(QPen(QColor("#1976d2"), 2))
        p.drawRect(box)

    def mousePressEvent(self, e):
        self.start = self._page(e.position())

    def mouseMoveEvent(self, e):
        if self.start:
            (x0, y0), (x1, y1) = self.start, self._page(e.position())
            if x0 != x1 and y0 != y1:
                self.region = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                self.update()

    def mouseReleaseEvent(self, e):
        if self.start and self.start != self._page(e.position()):
            self.selected.emit(self.region)
        self.start = None


class ShippingDialog(QDialog):
    def __init__(self, parent, shipment):
        super().__init__(parent)
        self.setWindowTitle("Versandmarke aufbereiten")
        self.ship, self.items = shipment, []
        self.auto = shipment.region
        self.page = PageView(shipment.page, shipment.region)
        self.page.selected.connect(self._region)
        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(640, 300)
        self.preview.setStyleSheet("background: #7d8590;")
        self.info = QLabel(wordWrap=True)
        left, right = QVBoxLayout(), QVBoxLayout()
        left.addWidget(QLabel("Erkannte Marke. Bei Bedarf mit der Maus neu aufziehen:"))
        left.addWidget(self.page, 1)
        reset = QPushButton("Automatischer Bereich", autoDefault=False)
        reset.clicked.connect(lambda: self._region(self.auto))
        left.addWidget(reset)
        right.addWidget(QLabel("So wird gedruckt (Endlosband 62 mm):"))
        right.addWidget(self.preview)
        right.addWidget(self.info)
        right.addStretch()
        box = QDialogButtonBox()
        box.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        self.ok = box.addButton("Übernehmen", QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok.setDefault(True)
        self.ok.setFocus()
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        right.addWidget(box)
        lay = QHBoxLayout(self)
        lay.addLayout(left, 1)
        lay.addLayout(right)
        self._region(shipment.region)

    def _region(self, region):
        self.ship.region = self.page.region = region
        self.page.update()
        self.items = shipping.to_items(self.ship.parts())
        self.ok.setEnabled(bool(self.items))
        if not self.items:
            self.preview.clear()
            self.info.setText("Der gewählte Bereich ist leer.")
            return
        width = max(i.rect().right() for i in self.items)
        img = render(self.items, width, shipping.HEIGHT)
        self.preview.setPixmap(QPixmap.fromImage(qimage_from_pil(img)).scaled(
            620, 280, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        codes = [c for i in self.items for c in i.p["codes"]]
        bad = shipping.readable(img, codes)
        length = (width + 2 * shipping.TAPE.feed_margin) / DPMM
        text = f"Etikettenlänge: {length:.0f} mm\n"
        if not codes:
            text += "⚠ Im gewählten Bereich wurde kein Bar- oder Matrixcode erkannt. Bitte Ergebnis genau prüfen."
        elif bad:
            text += "⚠ Im Druckbild nicht lesbar: " + ", ".join(bad)
        else:
            text += f"✓ Alle Codes im Druckbild lesbar ({len(codes)}): " + ", ".join(codes)
        self.info.setText(text + "\n\nBitte vor dem Drucken prüfen, ob Adresse und alle Angaben vollständig sind.")


class Panel(QScrollArea):
    """Einstellungen für Etikett und ausgewähltes Objekt."""

    def __init__(self, win):
        super().__init__()
        self.win, self.scene, self.item, self.busy = win, win.scene, None, False
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(350)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addWidget(self._label_group())
        lay.addWidget(self._table_group())
        lay.addWidget(self._item_group())
        self.hint = QLabel("Objekt über die Werkzeugleiste einfügen oder auf dem Etikett anklicken.\n\n"
                           "Bilder und PDFs lassen sich auch hineinziehen.", wordWrap=True)
        lay.addWidget(self.hint)
        lay.addStretch()
        self.setWidget(body)

    def _mm(self, lo=-1000, hi=1100):
        s = QDoubleSpinBox(minimum=lo, maximum=hi, decimals=1, singleStep=0.5, suffix=" mm")
        s.setKeyboardTracking(False)
        return s

    def _label_group(self):
        g = QGroupBox("Etikett")
        self.lf = f = QFormLayout(g)
        self.l_type = QComboBox()
        for l in LABELS:
            self.l_type.addItem(l.name, l.id)
        self.l_orient = QComboBox()
        self.l_orient.addItems(["Querformat", "Hochformat"])
        self.l_auto = QCheckBox("Länge automatisch")
        self.l_len = self._mm(12.7, 1000)
        self.l_info = QLabel()
        f.addRow("Rolle:", self.l_type)
        f.addRow("Ausrichtung:", self.l_orient)
        f.addRow("", self.l_auto)
        f.addRow("Länge:", self.l_len)
        f.addRow("Größe:", self.l_info)
        self.l_type.activated.connect(self._label_edit)
        self.l_orient.activated.connect(self._label_edit)
        self.l_auto.toggled.connect(self._label_edit)
        self.l_len.valueChanged.connect(self._label_edit)
        return g

    def _table_group(self):
        self.t_box = g = QGroupBox("Liste für Seriendruck")
        lay = QHBoxLayout(g)
        self.t_info = QLabel(wordWrap=True)
        off = QPushButton("Entfernen")
        off.clicked.connect(self.win.remove_table)
        lay.addWidget(self.t_info, 1)
        lay.addWidget(off)
        return g

    def _insert_field(self, *_):
        name = self.field.currentData()
        self.field.setCurrentIndex(0)
        if name and self.item:
            self.text.insertPlainText("{" + name + "}")
            self.text.setFocus()

    def _item_group(self):
        self.g = g = QGroupBox("Objekt")
        self.f = f = QFormLayout(g)
        self.rows = {}

        def row(key, title, widget, kinds):
            f.addRow(title, widget)
            self.rows[key] = (widget, kinds)
            return widget

        every = tuple(NAMES)
        self.text = row("text", "Inhalt:", QPlainTextEdit(), ("text", "qr", "barcode"))
        self.text.setFixedHeight(90)
        self.text.setTabChangesFocus(True)
        self.field = row("field", "Spalte:", QComboBox(), ("text", "qr", "barcode"))
        self.field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.field.activated.connect(self._insert_field)
        self.num = row("num", "Hochzählen:", QComboBox(), ("text", "qr", "barcode"))
        self.num.setToolTip("Diese Zahl erhöht sich beim Drucken von Etikett zu Etikett")
        self.num.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.font_ = row("font", "Schrift:", QFontComboBox(), ("text",))
        self.font_.setSizePolicy(self.l_type.sizePolicy())
        self.font_.setMinimumContentsLength(12)
        self.size = row("size", "Größe:", QDoubleSpinBox(minimum=4, maximum=800, decimals=1, suffix=" pt"), ("text",))
        style = QWidget()
        h = QHBoxLayout(style)
        h.setContentsMargins(0, 0, 0, 0)
        self.bold, self.italic = QCheckBox("Fett"), QCheckBox("Kursiv")
        h.addWidget(self.bold)
        h.addWidget(self.italic)
        h.addStretch()
        row("style", "Stil:", style, ("text",))
        self.align = row("align", "Zeilen:", QComboBox(), ("text",))
        for t, v in (("Linksbündig", "left"), ("Zentriert", "center"), ("Rechtsbündig", "right")):
            self.align.addItem(t, v)
        self.shrink = row("shrink", "", QCheckBox("Im Seriendruck verkleinern, falls zu lang"), ("text",))
        self.shrink.toggled.connect(lambda v: self._set("shrink", v))
        self.btype = row("type", "Typ:", QComboBox(), ("barcode",))
        for t, v in (("Code 128", "code128"), ("Code 39", "code39"), ("EAN-13", "ean13"), ("EAN-8", "ean8")):
            self.btype.addItem(t, v)
        self.show_text = row("show_text", "", QCheckBox("Klartext anzeigen"), ("barcode",))
        self.ec = row("ec", "Fehlerkorrektur:", QComboBox(), ("qr",))
        for t, v in (("Niedrig", "l"), ("Mittel", "m"), ("Hoch", "q"), ("Sehr hoch", "h")):
            self.ec.addItem(t, v)
        self.dither = row("dither", "", QCheckBox("Graustufen rastern (Fotos)"), ("image",))
        self.threshold = row("threshold", "Schwelle:", QSlider(Qt.Orientation.Horizontal, minimum=1, maximum=255), ("image",))
        self.stroke = row("stroke", "Strichstärke:", self._mm(0.1, 50), ("rect",))
        self.radius = row("radius", "Eckenradius:", self._mm(0, 50), ("rect",))
        self.filled = row("filled", "", QCheckBox("Gefüllt"), ("rect",))
        self.x_, self.y_ = row("x", "X:", self._mm(), every), row("y", "Y:", self._mm(), every)
        self.w_ = row("w", "Breite:", self._mm(0.1), ("image", "qr", "barcode", "rect"))
        self.h_ = row("h", "Höhe:", self._mm(0.1), ("image", "barcode", "rect"))
        self.rot = row("rot", "Drehung:", QComboBox(), every)
        for r in (0, 90, 180, 270):
            self.rot.addItem(f"{r}°", r)
        tools = QWidget()
        h = QHBoxLayout(tools)
        h.setContentsMargins(0, 0, 0, 0)
        for icon, symbol, tip, fn in (
            ("align-horizontal-center", "↔", "Waagerecht zentrieren", lambda: self.win.center("x")),
            ("align-vertical-center", "↕", "Senkrecht zentrieren", lambda: self.win.center("y")),
            ("zoom-fit-best", "⤢", "Auf Etikettengröße bringen", self.win.fit_item),
            ("object-order-front", "▲", "Nach vorne", lambda: self.win.order(1)),
            ("object-order-back", "▼", "Nach hinten", lambda: self.win.order(-1)),
            ("edit-delete", "✕", "Löschen", self.win.delete),
        ):
            b = QToolButton(icon=QIcon.fromTheme(icon), toolTip=tip)
            if b.icon().isNull():
                b.setText(symbol)
            b.clicked.connect(fn)
            h.addWidget(b)
        h.addStretch()
        row("tools", "Anordnen:", tools, every)

        self.text.textChanged.connect(lambda: self._set("text", self.text.toPlainText()))
        self.font_.currentFontChanged.connect(lambda q: self._set("font", q.family()))
        self.size.valueChanged.connect(lambda v: self._set("size", v))
        self.bold.toggled.connect(lambda v: self._set("bold", v))
        self.italic.toggled.connect(lambda v: self._set("italic", v))
        self.show_text.toggled.connect(lambda v: self._set("show_text", v))
        self.filled.toggled.connect(lambda v: self._set("filled", v))
        self.dither.toggled.connect(lambda v: self._set("dither", v))
        self.threshold.valueChanged.connect(lambda v: self._set("threshold", v))
        self.stroke.valueChanged.connect(lambda v: self._set("stroke", max(1, round(v * DPMM))))
        self.radius.valueChanged.connect(lambda v: self._set("radius", round(v * DPMM)))
        for combo, key in ((self.align, "align"), (self.btype, "type"), (self.ec, "ec"), (self.num, "num")):
            combo.activated.connect(lambda _i, c=combo, k=key: self._set(k, c.currentData()))
        for s in (self.x_, self.y_):
            s.valueChanged.connect(self._move)
        self.w_.valueChanged.connect(lambda v: self._resize("w", v))
        self.h_.valueChanged.connect(lambda v: self._resize("h", v))
        self.rot.activated.connect(self._rotate)
        return g

    # --- Eingaben übernehmen ---
    def _label_edit(self, *_):
        if self.busy:
            return
        s = self.scene
        s.label = BY_ID[self.l_type.currentData()]
        # landscape heißt: Schrift läuft in Bandrichtung. Bei 62 × 29 mm ist das Hochformat.
        s.landscape = (self.l_orient.currentIndex() == 0) != bool(s.label.wider_than_long)
        s.auto = self.l_auto.isChecked()
        s.length_mm = self.l_len.value()
        self.win.view.fit()
        self.win.changed()

    def _set(self, key, value):
        if self.busy or not self.item:
            return
        self.item.p[key] = value
        self.item.refresh()
        self.win.changed(fit=True)

    def _move(self, *_):
        if not self.busy and self.item:
            self.item.setPos(self.x_.value() * DPMM, self.y_.value() * DPMM)
            self.win.changed(fit=True)

    def _resize(self, dim, v):
        if self.busy or not self.item:
            return
        i, v = self.item, v * DPMM
        if i.kind == "image":
            f = v / getattr(i, dim)
            i.w, i.h = i.w * f, i.h * f
        elif i.kind == "qr":
            i.w = i.h = v
        else:
            setattr(i, dim, v)
        i.refresh()
        self.win.changed(fit=True)

    def _rotate(self, *_):
        if self.item:
            self.item.rotate_to(self.rot.currentData())
            self.win.changed(fit=True)

    # --- Anzeige aktualisieren ---
    def sync(self):
        self.busy = True
        s = self.scene
        self.l_type.setCurrentIndex(self.l_type.findData(s.label.id))
        self.l_orient.setCurrentIndex(0 if s.landscape != bool(s.label.wider_than_long) else 1)
        self.l_auto.setChecked(s.auto)
        self.l_len.setValue(s.length_mm)
        self.lf.setRowVisible(self.l_auto, s.label.continuous)
        self.lf.setRowVisible(self.l_len, s.label.continuous and not s.auto)
        r = s.paper_rect()
        self.l_info.setText(f"{r.width() / DPMM:.0f} × {r.height() / DPMM:.0f} mm")

        self.t_box.setVisible(s.table is not None)
        if s.table:
            self.t_info.setText(f"{Path(s.table.path).name}\n{len(s.table.rows)} Zeilen, "
                                f"{len(s.table.headers)} Spalten")

        sel = [i for i in s.selectedItems() if isinstance(i, LabelItem)]
        self.item = i = sel[0] if len(sel) == 1 else None
        self.g.setVisible(i is not None)
        self.hint.setVisible(i is None)
        if i:
            self.g.setTitle(NAMES[i.kind])
            p = i.p
            for w, kinds in self.rows.values():
                self.f.setRowVisible(w, i.kind in kinds)
            if "text" in p and self.text.toPlainText() != p["text"]:
                self.text.setPlainText(p["text"])
            self.f.setRowVisible(self.field, s.table is not None and "num" in p)
            self.f.setRowVisible(self.shrink, i.kind == "text" and s.is_merge() and bool(table.fields(p["text"])))
            if s.table:
                self.field.clear()
                self.field.addItem("Einfügen …", "")
                for h in s.table.headers:
                    self.field.addItem(h, h)
            if i.kind == "text":
                self.shrink.setChecked(p["shrink"])
            if "num" in p:
                self.num.clear()
                self.num.addItem("Nein", -1)
                for n, m in enumerate(numbers(p["text"])):
                    before = p["text"][:m.start()].split("\n")[-1][-14:]
                    self.num.addItem(f"{before}[{m[0]}]", n)
                self.num.setCurrentIndex(max(0, self.num.findData(p["num"])))
                self.num.setEnabled(self.num.count() > 1)
            if i.kind == "text":
                if self.font_.currentFont().family() != p["font"]:
                    self.font_.setCurrentFont(QFont(p["font"]))
                self.size.setValue(p["size"])
                self.bold.setChecked(p["bold"])
                self.italic.setChecked(p["italic"])
                self.align.setCurrentIndex(self.align.findData(p["align"]))
            elif i.kind == "barcode":
                self.btype.setCurrentIndex(self.btype.findData(p["type"]))
                self.show_text.setChecked(p["show_text"])
            elif i.kind == "qr":
                self.ec.setCurrentIndex(self.ec.findData(p["ec"]))
            elif i.kind == "image":
                self.dither.setChecked(p["dither"])
                self.threshold.setValue(p["threshold"])
                self.f.setRowVisible(self.threshold, not p["dither"])
            elif i.kind == "rect":
                self.stroke.setValue(p["stroke"] / DPMM)
                self.radius.setValue(p["radius"] / DPMM)
                self.filled.setChecked(p["filled"])
            self.x_.setValue(i.x() / DPMM)
            self.y_.setValue(i.y() / DPMM)
            self.w_.setValue(i.w / DPMM)
            self.h_.setValue(i.h / DPMM)
            self.rot.setCurrentIndex(self.rot.findData(i.rot))
        self.busy = False


class MainWindow(QMainWindow):
    def __init__(self, path=None):
        super().__init__()
        self.settings = QSettings("ql-etikett", "ql-etikett")
        self.path = None
        self.scene = LabelScene()
        self.scene.label = BY_ID.get(self.settings.value("label", "62"), BY_ID["62"])
        self.scene.landscape = not self.scene.label.wider_than_long
        self.view = View(self.scene)
        self.panel = Panel(self)
        body = QWidget()
        h = QHBoxLayout(body)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.view, 1)
        h.addWidget(self.panel)
        self.setCentralWidget(body)
        self._actions()
        self.timer = QTimer(self, singleShot=True, interval=350)
        self.timer.timeout.connect(self._snapshot)
        self.undo_stack, self.redo_stack, self.state, self.saved = [], [], None, None
        self.scene.edited.connect(self.changed)
        self.scene.selectionChanged.connect(self.panel.sync)
        self.view.dropped.connect(self.open_any)
        self.resize(1150, 680)
        self._reset()
        if path:
            QTimer.singleShot(0, lambda: self.open_any(path))

    def _actions(self):
        tb = self.addToolBar("Werkzeuge")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        S = QKeySequence.StandardKey

        def act(text, icon, fn, key=None, bar=True):
            a = QAction(QIcon.fromTheme(icon), text, self)
            a.triggered.connect(lambda _=False: fn())
            if key:
                a.setShortcut(QKeySequence(key))
                a.setToolTip(f"{text} ({a.shortcut().toString(QKeySequence.SequenceFormat.NativeText)})")
            (tb if bar else self).addAction(a)
            return a

        act("Neu", "document-new", self.new, S.New)
        act("Öffnen", "document-open", self.open, S.Open)
        act("Speichern", "document-save", self.save, S.Save)
        act("Speichern unter", "document-save-as", self.save_as, "Ctrl+Shift+S", bar=False)
        tb.addSeparator()
        self.a_undo = act("Rückgängig", "edit-undo", self.undo, "Ctrl+Z")
        self.a_redo = act("Wiederholen", "edit-redo", self.redo, "Ctrl+Shift+Z")
        tb.addSeparator()
        act("Text", "insert-text", self.add_text, "Ctrl+T")
        act("Bild/PDF", "insert-image", self.add_image, "Ctrl+I")
        act("QR-Code", "view-barcode-qr", lambda: self.add(LabelItem("qr", 250, 250)))
        act("Barcode", "view-barcode", lambda: self.add(LabelItem("barcode", 400, 150)))
        act("Rahmen", "draw-rectangle", lambda: self.add(LabelItem("rect", 300, 150)))
        act("Linie", "draw-line", lambda: self.add(LabelItem("rect", 300, 4, filled=True)))
        tb.addSeparator()
        act("Liste", "x-office-spreadsheet", self.open_table, "Ctrl+L")
        act("Versandmarke", "package-x-generic", self.open_shipping, "Ctrl+M")
        act("Drucken", "document-print", self.print, S.Print)

        # Kürzel gelten nur in der Zeichenfläche, damit Textfelder normal funktionieren.
        for key, fn in ((S.Delete, self.delete), (S.Copy, self.copy), (S.Cut, self.cut), (S.Paste, self.paste),
                        ("Ctrl+D", self.duplicate), (S.SelectAll, self.select_all)):
            a = QAction(self.view)
            a.setShortcut(QKeySequence(key))
            a.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            a.triggered.connect(lambda _=False, f=fn: f())
            self.view.addAction(a)
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            for mod, n in (("", 1), ("Shift+", 12)):
                a = QAction(self.view)
                a.setShortcut(QKeySequence(mod + key))
                a.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                a.triggered.connect(lambda _=False, x=dx * n, y=dy * n: self.nudge(x, y))
                self.view.addAction(a)

    # --- Zustand, Rückgängig ---
    def _dump(self):
        return json.dumps(self.scene.to_dict(), ensure_ascii=False)

    def _reset(self):
        """Aktueller Stand gilt als gespeichert, Verlauf leeren."""
        self.timer.stop()
        self.undo_stack, self.redo_stack = [], []
        self.state = self.saved = self._dump()
        self.view.fit()
        self._refresh_ui()

    def changed(self, fit=False):
        self.panel.sync()
        self.scene.update()
        if fit:
            self.view.fit()
        self.timer.start()

    def _snapshot(self):
        self.timer.stop()
        now = self._dump()
        if now != self.state:
            self.undo_stack.append(self.state)
            del self.undo_stack[:-100]
            self.redo_stack.clear()
            self.state = now
        self._refresh_ui()

    def _refresh_ui(self):
        self.panel.sync()
        self.a_undo.setEnabled(bool(self.undo_stack))
        self.a_redo.setEnabled(bool(self.redo_stack))
        name = Path(self.path).name if self.path else "Neues Etikett"
        self.setWindowTitle(f"{name}[*] – QL-Etikett")
        self.setWindowModified(self.state != self.saved)

    def _step(self, src, dst):
        self._snapshot()
        if src:
            dst.append(self.state)
            self.state = src.pop()
            self.scene.load_dict(json.loads(self.state))
            self._load_table_ref()
            self.timer.stop()
            self.view.fit()
            self._refresh_ui()

    def undo(self):
        self._step(self.undo_stack, self.redo_stack)

    def redo(self):
        self._step(self.redo_stack, self.undo_stack)

    # --- Dateien ---
    def _may_discard(self):
        self._snapshot()
        if self.state == self.saved:
            return True
        B = QMessageBox.StandardButton
        box = QMessageBox(QMessageBox.Icon.Question, "Etikett speichern?",
                          "Das Etikett wurde geändert. Änderungen speichern?", B.Save | B.Discard | B.Cancel, self)
        for button, text in ((B.Save, "Speichern"), (B.Discard, "Verwerfen"), (B.Cancel, "Abbrechen")):
            box.button(button).setText(text)
        r = box.exec()
        return self.save() if r == B.Save else r == B.Discard

    def new(self):
        if self._may_discard():
            self.scene.clear()
            self.scene.table = self.scene.table_ref = None
            self.path = None
            self._reset()

    def open(self):
        f, _ = QFileDialog.getOpenFileName(self, "Etikett öffnen", self._dir(),
                                           f"Etiketten und Versandmarken (*.ptl {PATTERN});;{FILTER}")
        if f:
            self.open_any(f)

    def open_any(self, path):
        if path.lower().endswith(table.EXTENSIONS):
            return self.load_table(path)
        if not path.lower().endswith(".ptl"):
            # Auf leerem Etikett: Versandmarken aufbereiten, alles andere als Bild einfügen.
            if self.scene.label_items() or not self.load_shipping(path, only_with_codes=True):
                self.insert_file(path)
            return
        if not self._may_discard():
            return
        try:
            self.scene.load_dict(json.loads(Path(path).read_text("utf-8")))
        except (OSError, ValueError, KeyError, TypeError) as e:
            QMessageBox.warning(self, "Öffnen", f"Die Datei konnte nicht geöffnet werden:\n{e}")
            return
        self.path = path
        self.settings.setValue("dir", str(Path(path).parent))
        self._load_table_ref()
        self._reset()

    def _dir(self):
        return self.settings.value("dir", str(Path.home()))

    def save(self):
        return self._write(self.path) if self.path else self.save_as()

    def save_as(self):
        f, _ = QFileDialog.getSaveFileName(self, "Etikett speichern", self.path or self._dir() + "/Etikett.ptl", FILTER)
        if not f:
            return False
        return self._write(f if f.lower().endswith(".ptl") else f + ".ptl")

    def _write(self, path):
        self._snapshot()
        try:
            Path(path).write_text(self.state, "utf-8")
        except OSError as e:
            QMessageBox.warning(self, "Speichern", f"Speichern fehlgeschlagen:\n{e}")
            return False
        self.path, self.saved = path, self.state
        self.settings.setValue("dir", str(Path(path).parent))
        self._refresh_ui()
        return True

    def closeEvent(self, e):
        if self._may_discard():
            self.settings.setValue("label", self.scene.label.id)
            self.timer.stop()
            self.scene.selectionChanged.disconnect(self.panel.sync)  # Szene wird vor dem Panel zerstört
            e.accept()
        else:
            e.ignore()

    # --- Objekte ---
    def selected(self):
        return [i for i in self.scene.selectedItems() if isinstance(i, LabelItem)]

    def add(self, item, keep_pos=False):
        s = self.scene
        items = s.label_items()
        item.setZValue(max([i.zValue() for i in items], default=0) + 1)
        if not keep_pos:
            # Auf Bändern mit automatischer Länge hinten anfügen, sonst mittig einsetzen.
            w, h = s.page_size()
            x, y = max(0, (w - item.w) // 2), max(0, (h - item.h) // 2)
            if s.auto_axis() == "x":
                x = max([i.rect().right() + 24 for i in items], default=0)
            elif s.auto_axis() == "y":
                y = max([i.rect().bottom() + 24 for i in items], default=0)
            item.setPos(x, y)
        s.clearSelection()
        s.addItem(item)
        item.setSelected(True)
        self.view.setFocus()
        self.changed(fit=True)

    def add_text(self):
        self.add(LabelItem("text"))
        self.panel.text.setFocus()
        self.panel.text.selectAll()

    def add_image(self):
        f, _ = QFileDialog.getOpenFileName(self, "Bild oder PDF einfügen", self._dir(), f"Bilder und PDF ({PATTERN})")
        if f:
            self.settings.setValue("dir", str(Path(f).parent))
            self.insert_file(f)

    # --- Liste für den Seriendruck ---
    def open_table(self):
        f, _ = QFileDialog.getOpenFileName(self, "Liste öffnen", self._dir(), f"Excel und CSV ({TABLE_PATTERN})")
        if f:
            self.settings.setValue("dir", str(Path(f).parent))
            self.load_table(f)

    def load_table(self, path):
        try:
            names = table.sheets(path)
            if not names:
                raise ValueError("Die Datei ist leer.")
            name = names[0]
            if len(names) > 1:
                name, ok = QInputDialog.getItem(self, "Liste öffnen", "Tabellenblatt:", names, 0, False)
                if not ok:
                    return
            t = table.read(path, name)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Liste öffnen", f"Die Liste konnte nicht gelesen werden:\n{e}")
            return
        s = self.scene
        s.table, s.table_ref = t, t.ref
        if not s.label_items():  # Startvorschlag: die ersten Spalten untereinander
            self.add(LabelItem("text", text="\n".join("{" + h + "}" for h in t.headers[:4])))
        self.changed(fit=True)
        self._snapshot()
        self.statusBar().showMessage("Liste geladen. Spalten rechts unter „Spalte“ einfügen.", 8000)

    def remove_table(self):
        self.scene.table = self.scene.table_ref = None
        self.changed()

    def _load_table_ref(self, refresh=False):
        """Liste zum gespeicherten Verweis laden. False, wenn das nicht geht."""
        s = self.scene
        if not s.table_ref:
            s.table = None
            return True
        if s.table and s.table.ref == s.table_ref and not refresh:
            return True
        try:
            s.table = table.read(s.table_ref["path"], s.table_ref["sheet"])
            return True
        except (OSError, ValueError, KeyError, TypeError) as e:
            s.table = None
            QMessageBox.warning(self, "Liste", f"Die Liste zum Etikett konnte nicht gelesen werden:\n{e}")
            return False

    def open_shipping(self):
        f, _ = QFileDialog.getOpenFileName(self, "Versandmarke öffnen", self._dir(), f"PDF und Bilder ({PATTERN})")
        if f and self._may_discard():
            self.settings.setValue("dir", str(Path(f).parent))
            self.load_shipping(f)

    def load_shipping(self, path, only_with_codes=False):
        """Marke aufbereiten. False, wenn die Datei wie ein gewöhnliches Bild behandelt werden soll."""
        page, ship = 1, None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            pages = shipping.candidate_pages(path)
            if len(pages) == 1:
                ship = shipping.Shipment(path, pages[0])
        except (OSError, ValueError, Image.DecompressionBombError) as e:
            error = str(e)
            pages = None
        finally:
            QApplication.restoreOverrideCursor()
        if pages is None:
            QMessageBox.warning(self, "Versandmarke", f"Die Datei konnte nicht gelesen werden:\n{error}")
            return True
        if ship is None:
            if not pages:
                if only_with_codes:
                    return False
                pages = list(range(1, pdf_pages(path) + 1))
            choice, ok = QInputDialog.getItem(self, "Versandmarke", "Welche Seite enthält die Marke?",
                                              [str(p) for p in pages], 0, False)
            if not ok:
                return True
            page = int(choice)
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                ship = shipping.Shipment(path, page)
            finally:
                QApplication.restoreOverrideCursor()
        if only_with_codes and not ship.codes:
            return False
        dlg = ShippingDialog(self, ship)
        if dlg.exec():
            s = self.scene
            s.clear()
            s.label, s.landscape, s.auto = shipping.TAPE, True, True
            s.table = s.table_ref = None
            for i in dlg.items:
                s.addItem(i)
            self.path = None
            self.changed(fit=True)
            self._snapshot()
            self.statusBar().showMessage("Marke übernommen. Mit „Drucken“ ausgeben.", 8000)
        return True

    def insert_file(self, path):
        page = 1
        pdf = path.lower().endswith(".pdf")
        try:
            n = pdf_pages(path) if pdf else 1
            if n > 1:
                page, ok = QInputDialog.getInt(self, "PDF einfügen", f"Seite (1–{n}):", 1, 1, n)
                if not ok:
                    return
            img = load_image(path, page)
        except (OSError, ValueError, Image.DecompressionBombError) as e:
            QMessageBox.warning(self, "Bild einfügen", f"Die Datei konnte nicht gelesen werden:\n{e}")
            return
        self.insert_image(img, dither=not pdf)

    def insert_image(self, img, dither=True):
        w, h = self.scene.page_size()
        axis = self.scene.auto_axis()
        fx = float("inf") if axis == "x" else w / img.width
        fy = float("inf") if axis == "y" else h / img.height
        f = min(fx, fy)
        self.add(LabelItem("image", img.width * f, img.height * f, data=image_to_b64(img), dither=dither,
                           threshold=160))

    def delete(self):
        for i in self.selected():
            self.scene.removeItem(i)
        self.changed(fit=True)

    def copy(self):
        items = self.selected()
        if items:
            m = QMimeData()
            m.setData(MIME, json.dumps([i.to_dict() for i in items]).encode())
            QApplication.clipboard().setMimeData(m)

    def cut(self):
        self.copy()
        self.delete()

    def _insert_dicts(self, dicts):
        new = []
        for d in dicts:
            it = LabelItem.from_dict(d)
            it.setPos(d["x"] + 24, d["y"] + 24)
            self.add(it, keep_pos=True)
            new.append(it)
        for it in new:
            it.setSelected(True)

    def paste(self):
        m = QApplication.clipboard().mimeData()
        if m.hasFormat(MIME):
            self._insert_dicts(json.loads(bytes(m.data(MIME))))
        elif m.hasImage():
            q = QApplication.clipboard().image()
            if not q.isNull():
                self.insert_image(pil_from_qimage(self._on_white(q)))
        elif m.hasText() and m.text().strip():
            self.add(LabelItem("text", text=m.text().strip()))

    @staticmethod
    def _on_white(q):
        out = q.convertToFormat(q.Format.Format_RGB32)
        out.fill(QColor("white"))
        p = QPainter(out)
        p.drawImage(0, 0, q)
        p.end()
        return out

    def duplicate(self):
        self._insert_dicts([i.to_dict() for i in self.selected()])

    def select_all(self):
        for i in self.scene.label_items():
            i.setSelected(True)

    def nudge(self, dx, dy):
        for i in self.selected():
            i.moveBy(dx, dy)

    def center(self, axis):
        w, h = self.scene.page_size()
        for i in self.selected():
            i.setX((w - i.w) / 2) if axis == "x" else i.setY((h - i.h) / 2)
        self.changed(fit=True)

    def order(self, d):
        zs = [i.zValue() for i in self.scene.label_items()]
        for i in self.selected():
            i.setZValue(max(zs) + 1 if d > 0 else min(zs) - 1)
        self.changed()

    def fit_item(self):
        """Objekt so groß wie möglich auf dem Etikett platzieren."""
        for i in self.selected():
            axis = self.scene.auto_axis()
            w, h = self.scene.page_size()
            f = min(float("inf") if axis == "x" else w / i.w, float("inf") if axis == "y" else h / i.h)
            if i.kind == "text":
                i.p["size"] = max(4.0, int(i.p["size"] * f * 10) / 10)
            else:
                i.w, i.h = i.w * f, i.h * f
            i.refresh()
            w, h = self.scene.page_size()
            i.setPos(i.x() if axis == "x" else (w - i.w) / 2, i.y() if axis == "y" else (h - i.h) / 2)
        self.changed(fit=True)

    # --- Drucken ---
    def print(self):
        # Liste frisch einlesen, damit Änderungen in Excel ankommen.
        if self.scene.table_ref and not self._load_table_ref(refresh=True):
            self.panel.sync()
            return
        self.panel.sync()
        errors, hints = self.scene.merge_problems() if self.scene.is_merge() else self.scene.problems()
        if errors:
            QMessageBox.warning(self, "Drucken", "So kann nicht gedruckt werden:\n\n" + "\n".join(errors))
            return
        dlg = PrintDialog(self, self.scene, hints)
        if dlg.exec():
            try:
                job = ql.send(dlg.job(), Path(self.path).stem if self.path else "Etikett")
            except ql.PrinterError as e:
                QMessageBox.warning(self, "Drucken", str(e))
                return
            if dlg.go_on.isChecked():
                self.scene.count(dlg.total * dlg.step.value())
                self.changed(fit=True)
                self._snapshot()
            self.statusBar().showMessage(f"An den Drucker gesendet ({job})", 8000)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("ql-etikett")
    app.setApplicationDisplayName("QL-Etikett")
    app.setDesktopFileName("ql-etikett")
    QLocale.setDefault(QLocale("de_DE"))
    tr = QTranslator(app)
    if tr.load("qtbase_de", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(tr)
    win = MainWindow(sys.argv[1] if len(sys.argv) > 1 else None)
    win.show()
    sys.exit(app.exec())
