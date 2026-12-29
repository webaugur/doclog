#!/usr/bin/env bash
# Build packaging/out/ammonite-doclog_<version>-1_all.deb. Needs no root and installs nothing.
set -euo pipefail
cd "$(dirname "$0")/.."
PKG=ammonite-doclog
VER="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' bin/doclog)-1"
OUT="$PWD/packaging/out"; DEB="$OUT/$PKG"_"$VER"_all.deb
D="$(mktemp -d)"; trap 'rm -rf "$D"' EXIT
L="$D/usr/lib/$PKG"; U="$D/usr/lib/systemd/user"; SH="$D/usr/share"
install -d "$D/DEBIAN" "$D/usr/bin" "$L" "$U/timers.target.wants" "$U/default.target.wants" "$SH/doclog/sources.d" \
  "$SH/dbus-1/services" "$SH/gnome-shell/search-providers" "$SH/applications" "$SH/doc/$PKG"
install -m 755 bin/doclog search-provider/doclog-search-provider search-provider/doclog-search-reindex "$L/"
install -m 644 search-provider/dlsearch.py search-provider/dlapi.py "$L/"
sed -i '1s|.*|#!/usr/bin/python3|' "$L/doclog" "$L/doclog-search-provider" "$L/doclog-search-reindex"
ln -s "../lib/$PKG/doclog" "$D/usr/bin/doclog"
install -m 644 systemd/doclog-* "$U/"
ln -s ../doclog-index.timer "$U/timers.target.wants/doclog-index.timer"
ln -s ../doclog-watch.service "$U/default.target.wants/doclog-watch.service"
printf '[D-BUS Service]\nName=com.webaugur.Doclog\nExec=/usr/lib/%s/doclog-search-provider\n' "$PKG" > "$SH/dbus-1/services/com.webaugur.Doclog.service"
cat > "$SH/gnome-shell/search-providers/com.webaugur.Doclog.search-provider.ini" <<EOF
[Shell Search Provider]
DesktopId=com.webaugur.Doclog.desktop
BusName=com.webaugur.Doclog
ObjectPath=/com/webaugur/Doclog
Version=2
EOF
cat > "$SH/applications/com.webaugur.Doclog.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Files (doclog)
Comment=Search the doclog catalogue
Icon=folder-documents
Exec=gio open file:///
NoDisplay=true
EOF
install -m 644 README.md "$SH/doc/$PKG/README.md"
cat > "$SH/doc/$PKG/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: doclog
Source: https://github.com/webaugur/doclog

Files: *
Copyright: 2026 David Norris
License: GPL-3.0-or-later
 On Debian and Ubuntu systems the full text of the GNU General Public
 License version 3 can be found in /usr/share/common-licenses/GPL-3.
EOF
printf '%s (%s) unstable; urgency=low\n\n  * First package: Search1 API, sources, GNOME search provider, background indexing.\n\n -- David Norris <david@localhost>  %s\n' "$PKG" "$VER" "$(date -R)" | gzip -9n > "$SH/doc/$PKG/changelog.Debian.gz"
cat > "$D/DEBIAN/control" <<EOF
Package: $PKG
Version: $VER
Architecture: all
Maintainer: David Norris <david@localhost>
Section: utils
Priority: optional
Installed-Size: $(du -ks --exclude=DEBIAN "$D" | cut -f1)
Homepage: https://github.com/webaugur/doclog
Depends: python3 (>= 3.11), python3-gi, gir1.2-glib-2.0
Suggests: git
Description: doclog file catalogue and desktop search for Ammonite
 Per-user catalogue of file names and who/what/why metadata, with background
 indexing, the com.webaugur.Doclog.Search1 D-Bus API and a GNOME Shell search
 provider. Indexing is off in the Live session.
EOF
chmod -R go-w,a+rX "$D"
mkdir -p "$OUT"; rm -f "$DEB"
dpkg-deb --root-owner-group --build "$D" "$DEB" >/dev/null
echo "built $DEB"
