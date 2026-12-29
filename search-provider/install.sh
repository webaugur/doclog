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
cp "$SRC/install/org.local.DoclogSearchProvider.desktop" "$H/.local/share/applications/"
cp "$SRC/install/org.local.DoclogSearchProvider.ini" "$SP/"
mkdir -p "$H/.local/share/gnome-shell/search-providers"
cp "$SRC/install/org.local.DoclogSearchProvider.ini" "$H/.local/share/gnome-shell/search-providers/"
for u in doclog-search-reindex.path doclog-search-reindex.service; do
  sed "s|@HOME@|$H|g" "$SRC/install/$u" > "$H/.config/systemd/user/$u"
done
systemctl --user daemon-reload
[ -e "$H/.cache/doclog-search/fts.db" ] || nice -n19 ionice -c3 "$SRC/doclog-search-reindex"
systemctl --user enable --now doclog-search-reindex.path
echo installed
