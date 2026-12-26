"""Listen aus CSV- und Excel-Dateien für den Seriendruck."""
import csv
import datetime
import re
from dataclasses import dataclass
from pathlib import Path

EXTENSIONS = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm")
FIELD = re.compile(r"\{([^{}\n]+)\}")


@dataclass
class Table:
    path: str
    sheet: str  # leer bei CSV
    headers: list
    rows: list  # je Zeile {Spalte: Text}

    @property
    def ref(self):
        return {"path": self.path, "sheet": self.sheet}


def _text(cell):
    """Zellwert so, wie man ihn auf einem Etikett erwartet."""
    v = cell.value
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Ja" if v else "Nein"
    if isinstance(v, datetime.datetime):
        if v.time() == datetime.time():
            return v.strftime("%d.%m.%Y")
        return v.strftime("%d.%m.%Y %H:%M")
    if isinstance(v, datetime.date):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, datetime.time):
        return v.strftime("%H:%M")
    if isinstance(v, (int, float)):
        fmt = cell.number_format or ""
        if re.fullmatch(r"0+", fmt):  # z. B. Postleitzahl 01067
            return str(round(v)).zfill(len(fmt))
        m = re.match(r"(?:#,##)?0\.(0+)", fmt)
        if m and "%" not in fmt and "E" not in fmt:
            return f"{v:.{len(m[1])}f}".replace(".", ",")
        return str(int(v)) if float(v).is_integer() else f"{v:.10g}".replace(".", ",")
    return str(v).strip()


def sheets(path):
    """Namen der nicht leeren Tabellenblätter; [""] bei CSV."""
    if Path(path).suffix.lower() not in (".xlsx", ".xlsm"):
        return [""]
    book = _book(path)
    return [s.title for s in book.worksheets if any(c.value is not None for r in s.iter_rows() for c in r)]


def _book(path):
    import openpyxl
    try:
        return openpyxl.load_workbook(path, data_only=True)
    except OSError:
        raise
    except Exception as e:  # openpyxl meldet beschädigte Dateien sehr unterschiedlich
        raise ValueError(f"Keine lesbare Excel-Datei ({e})") from e


def _read_csv(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    first, _, rest = text.partition("\n")
    m = re.fullmatch(r"sep=(.)\s*", first)  # von Excel geschriebene Kennzeile
    if m:
        delimiter, text = m[1], rest
    else:
        delimiter = max(";\t,|", key=first.count)
    return [[c.strip() for c in r] for r in csv.reader(text.splitlines(keepends=True), delimiter=delimiter)]


def read(path, sheet=""):
    """Liste lesen. Die erste nicht leere Zeile enthält die Spaltennamen."""
    path = str(Path(path).absolute())
    if Path(path).suffix.lower() in (".xlsx", ".xlsm"):
        book = _book(path)
        if sheet and sheet not in book.sheetnames:
            raise ValueError(f"Das Tabellenblatt „{sheet}“ gibt es nicht mehr.")
        ws = book[sheet] if sheet else book.worksheets[0]
        sheet = ws.title
        lines = [[_text(c) for c in row] for row in ws.iter_rows()]
    else:
        lines = _read_csv(path)
    lines = [l for l in lines if any(l)]
    if len(lines) < 2:
        raise ValueError("Die Liste braucht eine Kopfzeile mit Spaltennamen und mindestens eine Datenzeile.")
    width = max(len(l) for l in lines)
    lines = [l + [""] * (width - len(l)) for l in lines]
    used = [n for n in range(width) if any(l[n] for l in lines)]
    headers = []
    for n in used:
        name = base = re.sub(r"[{}\s]+", " ", lines[0][n]).strip() or f"Spalte {n + 1}"
        k = 2
        while name.lower() in [h.lower() for h in headers]:
            name, k = f"{base} {k}", k + 1
        headers.append(name)
    rows = [dict(zip(headers, (l[n] for n in used))) for l in lines[1:]]
    return Table(path, sheet, headers, rows)


def fields(text):
    """Namen aller Platzhalter im Text."""
    return [m[1].strip() for m in FIELD.finditer(text)]


def fill(text, row):
    """Platzhalter ersetzen. Zeilen, die nur aus leeren Feldern bestehen, entfallen."""
    values = {k.lower(): v for k, v in row.items()}
    out = []
    for line in text.split("\n"):
        known = [f for f in fields(line) if f.lower() in values]
        new = FIELD.sub(lambda m: values.get(m[1].strip().lower(), m[0]), line)
        if known and not any(values[f.lower()] for f in known) and not FIELD.sub("", line).strip():
            continue
        # Lücken durch leere Felder schließen ("Dr.  Muster")
        out.append(re.sub(r" {2,}", " ", new).strip() if known else new)
    return "\n".join(out)
