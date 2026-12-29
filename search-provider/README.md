# doclog-search-provider

GNOME Shell Overview search (org.gnome.Shell.SearchProvider2) over Pictor's doclog catalogue (~/Documents/.doclog/doclog.db, opened read-only only).

- dlsearch.py - shared code: FTS5 schema, query builder, Searcher (persistent read-only connection, reopens when fts.db is replaced)
- doclog-search-reindex - builds ~/.cache/doclog-search/fts.db (full: ~12 s, atomic tmp + os.replace; default: incremental via doclog's append-only events table)
- doclog-search-provider - D-Bus service org.local.DoclogSearchProvider (activated on demand, exits after 10 min idle)
- install.sh - user-level install, no sudo. Search provider .ini goes to ~/.local/share/flatpak/exports/share/gnome-shell/search-providers/ because GNOME Shell only scans XDG_DATA_DIRS for providers (not ~/.local/share).
- systemd user units doclog-search-reindex.path/.service (PathChanged on doclog.db + PathModified on doclog.db-wal; 3 s debounce, Nice=19, idle IO)

Tiers: A = annotated entries + repos/worktrees, B = dirs, C = files; each queried with bm25 (name > path > what > why/who > origin), merged with a tier bonus.
Force rebuild: doclog-search-reindex --full
