#!/bin/sh
# Legt einen Eintrag im Startmenü an (nur für den aktuellen Benutzer).
dir=$(dirname "$(readlink -f "$0")")
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$apps"
cat > "$apps/ql-etikett.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=QL-Etikett
Comment=Etiketten für den Brother QL-700 gestalten und drucken
Exec="$dir/ql-etikett.sh" %f
Icon=document-print
Categories=Office;
MimeType=application/pdf;
InitialPreference=1
EOF
echo "Startmenü-Eintrag angelegt: $apps/ql-etikett.desktop"
