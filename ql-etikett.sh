#!/bin/sh
# Startet das Etikettenprogramm; richtet bei Bedarf die Python-Umgebung ein.
self=$(readlink -f "$0")
dir=$(dirname "$self")
if ! cmp -s "$dir/requirements.txt" "$dir/.venv/ok"; then
    python3 -m venv --system-site-packages "$dir/.venv" &&
        "$dir/.venv/bin/pip" install -q -r "$dir/requirements.txt" &&
        cp "$dir/requirements.txt" "$dir/.venv/ok" || exit 1
fi
PYTHONPATH="$dir" exec "$dir/.venv/bin/python" -m ql_etikett "$@"
