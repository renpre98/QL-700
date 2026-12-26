#!/bin/sh
# Legt einen Eintrag im Startmenü an (nur für den aktuellen Benutzer).
dir=$(dirname "$(readlink -f "$0")")
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$apps"
cat > "$apps/ptouch.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=P-touch Etiketten
Comment=Etiketten für den Brother QL-700 gestalten und drucken
Exec="$dir/ptouch.sh" %f
Icon=document-print
Categories=Office;
EOF
echo "Startmenü-Eintrag angelegt: $apps/ptouch.desktop"
