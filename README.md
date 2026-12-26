# QL-Etikett für den Brother QL-700

Etiketten gestalten und drucken unter Linux. Das Programm erzeugt die Druckdaten selbst
(300 dpi, 1 Bit) und schickt sie über CUPS am Druckertreiber vorbei. Papierformat, Skalierung
und Drehung des Treibers spielen deshalb keine Rolle.

- Starten: `./ql-etikett.sh`
- Startmenü-Eintrag: `./install.sh`
- Tests: `.venv/bin/python -m unittest discover tests -t .`

Voraussetzung: ein in CUPS eingerichteter QL-700, für PDFs `poppler-utils`.

## Bedienung

- Graue Fläche = Papier, weiße Fläche = bedruckbar. Der graue Rand lässt sich technisch nicht bedrucken.
- Objekte ziehen; am blauen Griff vergrößern. Pfeiltasten verschieben um einen Punkt, mit Umschalt um 1 mm.
- Strg+D dupliziert, Strg+V fügt auch Bilder und Texte aus anderen Programmen ein, Strg+Mausrad zoomt.
- Bilder und PDFs hineinziehen; weiße Ränder werden automatisch abgeschnitten.
- Bei Endlosband richtet sich die Länge nach dem Inhalt, sofern „Länge automatisch“ aktiv ist.

## Fortlaufende Nummern

Text, QR-Code oder Barcode mit der Startnummer anlegen (z. B. `Regal 001`) und rechts unter „Hochzählen“
die Zahl wählen. Im Druckdialog Anzahl und Schrittweite angeben. Führende Nullen bleiben erhalten, bei
EAN wird die Prüfziffer neu berechnet. Mehrere Objekte zählen gemeinsam weiter.

## Seriendruck aus Excel oder CSV

„Liste“ öffnet eine `.xlsx`- oder `.csv`-Datei, deren erste Zeile die Spaltennamen enthält. Rechts unter
„Spalte“ lassen sich die Spalten als Platzhalter wie `{Name}` in Text, QR-Code und Barcode einfügen, auch
gemischt mit festem Text. Im Druckdialog die gewünschten Zeilen ankreuzen; jede ergibt ein Etikett.

- Textzeilen, deren Felder alle leer sind (z. B. ein Adresszusatz), entfallen.
- Texte, die über den Rand oder in ein Nachbarobjekt laufen würden, werden verkleinert, sofern das am Textobjekt eingeschaltet ist.
- Das Etikett speichert nur den Pfad zur Liste. Vor jedem Druck wird sie neu eingelesen.

## Versandmarken

PDF oder Bild einer Paketmarke auf das leere Fenster ziehen, über „Versandmarke“ öffnen oder
`./ql-etikett.sh marke.pdf` aufrufen. Das Programm sucht die Bar- und Matrixcodes, trennt die Marke
vom Beleg und legt Text und Barcodes nebeneinander auf 62-mm-Endlosband. Strichcodes behalten dabei
möglichst ihre Originalbreite. Danach wird das Druckbild wieder eingelesen und geprüft, ob alle Codes
lesbar sind. Alles geschieht lokal, die Marke wird nirgends hochgeladen.

Es gibt keine festen Vorlagen je Anbieter. Stimmt der erkannte Bereich nicht, lässt er sich im Dialog
mit der Maus neu aufziehen. Ob ein Versanddienst das umgeordnete Etikett annimmt, ist nicht garantiert:
Adresse und Angaben vor dem Aufkleben prüfen.

## Optional: eingelegte Rolle erkennen

Damit der Druckdialog Rolle und Fehler (Deckel offen, Band leer) anzeigt, braucht das Programm
Zugriff auf den Drucker:

    sudo cp 70-ql-etikett.rules /etc/udev/rules.d/
    sudo udevadm control --reload

Danach den Drucker einmal aus- und einschalten.

## Lizenz und Herkunft

Copyright (C) 2026 renpre98

Lizenziert unter der GNU General Public License, Version 3 (GPL-3.0), siehe [LICENSE](LICENSE).
Das Programm wird ohne jede Gewährleistung bereitgestellt.

Die Etikettenmaße stammen aus [brother_ql](https://github.com/pklaus/brother_ql) bzw. dem Fork
brother_ql-inventree (GPL-3.0). Die Oberfläche nutzt PyQt6 (GPL-3.0).

Dies ist kein offizielles Brother-Produkt. „Brother“ und „P-touch“ sind Marken der Brother Industries, Ltd.
