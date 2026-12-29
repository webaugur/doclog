#!/bin/sh
# User-level install of the doclog GNOME Shell search provider. No sudo needed.
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"
H="$HOME"
mkdir -p "$H/.local/bin" "$H/.config/systemd/user" "$H/.local/share/dbus-1/services" \
         "$H/.local/share/applications" "$H/.cache/doclog-search"
# GNOME Shell only scans XDG_DATA_DIRS (not ~/.local/share) for search-providers; flatpak's user
# export dir is a user-writable entry of XDG_DATA_DIRS, so the ini goes there (no sudo).
SP="$H/.local/share/flatpak/exports/share/gnome-shell/search-providers"
mkdir -p "$SP"
chmod +x "$SRC/doclog-search-provider" "$SRC/doclog-search-reindex"
ln -sfn "$SRC/doclog-search-provider" "$H/.local/bin/doclog-search-provider"
ln -sfn "$SRC/doclog-search-reindex" "$H/.local/bin/doclog-search-reindex"
sed "s|@HOME@|$H|g" "$SRC/install/org.local.DoclogSearchProvider.service" > "$H/.local/share/dbus-1/services/org.local.DoclogSearchProvider.service"
sed "s|@HOME@|$H|g" "$SRC/install/org.local.DoclogSearchProvider.desktop" > "$H/.local/share/applications/org.local.DoclogSearchProvider.desktop"
cp "$SRC/install/org.local.DoclogSearchProvider.ini" "$SP/"
mkdir -p "$H/.local/share/gnome-shell/search-providers"
cp "$SRC/install/org.local.DoclogSearchProvider.ini" "$H/.local/share/gnome-shell/search-providers/"
sed "s|@HOME@|$H|g" "$SRC/install/doclog-search-reindex.service" > "$H/.config/systemd/user/doclog-search-reindex.service"
# Watch every configured catalogue.
python3 - "$SRC" > "$H/.config/systemd/user/doclog-search-reindex.path" <<'PY'
import argparse, sys
sys.path.insert(0, sys.argv[1])
import dlsearch as D
m = D.load_doclog()
import os
cats = [m.resolve_catalogue(argparse.Namespace())] if os.environ.get("DOCLOG_DB") or os.environ.get("DOCLOG_ROOT") else m.catalogues()
watch = "".join("PathChanged=%s\nPathModified=%s-wal\n" % (c["db"], c["db"]) for c in cats)
with open(os.path.join(sys.argv[1], "install", "doclog-search-reindex.path")) as f:
    sys.stdout.write(f.read().replace("@WATCH@\n", watch))
PY
systemctl --user daemon-reload
nice -n19 ionice -c3 "$SRC/doclog-search-reindex"
systemctl --user enable --now doclog-search-reindex.path
echo installed
