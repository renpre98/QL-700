#!/bin/sh
# Startet das Etikettenprogramm; richtet beim ersten Mal die Python-Umgebung ein.
self=$(readlink -f "$0")
dir=$(dirname "$self")
if [ ! -f "$dir/.venv/ok" ]; then
    python3 -m venv --system-site-packages "$dir/.venv" &&
        "$dir/.venv/bin/pip" install -q -r "$dir/requirements.txt" &&
        touch "$dir/.venv/ok" || exit 1
fi
PYTHONPATH="$dir" exec "$dir/.venv/bin/python" -m ql_etikett "$@"
