# doclog - who / what / why / where / when for your files

A local command-line catalogue of the files and folders in your user folders, usable by people and by
bots, with a GNOME Shell search provider in search-provider/. Pure Python 3 stdlib + SQLite (WAL, FTS5).

    python3 -W ignore -m unittest discover -s tests     # tests, temp directories only

## Roots and databases
By default doclog catalogues the XDG Documents folder plus whichever of Desktop, Downloads, Music,
Pictures and Videos exist. Each root has its own database in $XDG_DATA_HOME/doclog/, so paths stay
relative to their root and entry ids stay stable. Plain commands use the primary (first) root.
--root picks another, and an absolute path given to add, annotate or show picks its own root.

## Configuration
Precedence: command-line flags, DOCLOG_DB / DOCLOG_ROOT / DOCLOG_ACTOR / DOCLOG_WHO,
$XDG_CONFIG_HOME/doclog/config.toml, /etc/doclog/doclog.toml, built-in defaults.

    roots = ["~/Documents", { path = "~/Archive", rules = "legacy" }]  # replaces the defaults
    extra_roots = ["~/Projects"]                                       # added to them
    # data_dir = "~/.local/share/doclog"
    # actor = "alice"
    # who = "alice"
    # enabled = true                   # false stops scans, background indexing and desktop search

    [scan]
    exclude = ["*.iso", "Private/*"]   # globs; with a slash they match the path from the root
    collapse = ["Cache*"]              # extra folders recorded as one entry
    hidden = false                     # index dot files
    mounts = "zfs"                     # zfs (cross into ZFS only), none, all
    zfs = true                         # refresh ZFS tables when ZFS is present
    auto_baseline = true
    batch_size = 2000                  # writes per transaction
    privacy = true                     # skip credential-like names, profiles and caches
    xattrs = ["user.xdg.tags"]         # the only extended attributes stored
    max_entries = 2000000

    [index]
    enabled = true                     # background indexing
    watch = true                       # live updates through inotify
    interval = 21600                   # seconds between full scans of a root
    debounce = 5                       # quiet seconds before applying changes
    max_delay = 60
    max_watches = 20000                # also capped at a quarter of fs.inotify.max_user_watches
    on_battery = true                  # allow later full scans on battery
    baseline_on_battery = false
    live = false                       # index in a Live session
    legacy = false                     # include 1.0-style catalogues
    respect_gnome = true               # stay off when GNOME Settings disables this search

A root table takes path, db, rules ("default" or "legacy") and its own scan table.

## Compatibility with doclog 1.0
If ~/Documents/.doclog/doclog.db exists and no roots are configured, doclog uses only that catalogue,
in place, with the 1.0 rules: hidden files are indexed and the first scan needs --baseline. Any root
that already holds .doclog/doclog.db is treated the same way. An explicit --db or --root (or the
matching variable) that names none of the configured catalogues also behaves as 1.0 did, including
the <root>/.doclog/doclog.db location. Commands, flags, exit codes, JSON keys and the schema are
unchanged. The privacy rules, limits and background indexing below do not apply to these catalogues.
The only shared changes are that git keeps its ownership check and that FIFOs and devices are never
read. To pin such a setup:

    roots = [{ path = "~/Documents", db = "~/Documents/.doclog/doclog.db", rules = "legacy" }]

## Privacy
These rules apply to new catalogues.
* Databases and the search index are 0600 in 0700 folders. Everything runs as the user.
* Skipped: hidden files, SSH and GnuPG folders, password stores, keyrings, browser and app profiles,
  version-control internals, caches, .env files, keys, certificates and similarly named files.
  A folder containing a .doclogignore file is skipped with everything in it.
* Only allowlisted user.* extended attributes are stored. Download URLs are not on the default list.
* Git remotes lose user names, passwords and query strings. Repositories owned by others are listed
  without details. Commit details are read through an empty repository of doclog's own, so a
  repository's config is never loaded.
* Symlinks are recorded but never followed. Sockets, FIFOs and devices are skipped, and so are
  bind-mount loops and paths deeper than 128 folders.
* A later scan deletes entries that have become excluded. Entries you annotated stay until you run
  doclog forget --excluded. Forgetting also blanks their history and rebuilds the search index.
* Limits: 16384 characters per field, 1024 characters and 32 terms per search, 10000 results,
  256 KiB of config.

## Background indexing
systemd/ holds the user units doclog-index.service, doclog-index.timer and doclog-watch.service, all
at low CPU and IO priority. They expect /usr/bin/doclog.
* doclog index scans each root that is due and refreshes the search index. The first scan is a baseline.
* doclog watch sleeps on inotify and updates only the folders that changed. inotify needs no
  privileges, unlike the filesystem-wide marks of fanotify. When watches run out, or inotify is
  missing, the timer covers what is left.
* Neither runs for root or system users. doclog makes no network connections.

## Search API
Session bus name com.webaugur.Doclog, object /com/webaugur/Doclog, interface com.webaugur.Doclog.Search1:

    Query(s query, a{sv} options) -> aa{sv}     # Search is an alias; options: limit, offset, sources, types, under, who
    GetItem(s id) -> a{sv}                      # Get(as ids) -> aa{sv}
    Activate(s id, a{sv} options) -> b
    ListSources() -> aa{sv}
    signal Changed(as sources); property Version (u) = 1

Results have id, source, type, title, path, description, who, what, why, origin, icon and score (higher first).
doclog query [--json] [--limit N] [--offset N] [--source S] [--type T] [--under DIR] [--who W] WORDS gives the same.
Sources are TOML manifests in /usr/share/doclog/sources.d/ and $XDG_DATA_HOME/doclog/sources.d/ with name, data,
format (default doclog-source), max_version, types, activate (allowed argv[0]) and placement (before-files or after-files).
The data file is {"format", "version", "records": [{id, type, name, description, keywords, icon, activate}]}.
packaging/build-deb.sh builds ammonite-doclog. Its search stays off for a user who still has the 1.0 provider
(~/.local/share/dbus-1/services/org.local.DoclogSearchProvider.service), and ~/.local/bin/doclog keeps winning in PATH.

## What it records per entry
* who / what / why / where(origin) / when_added, each tagged manual vs inferred (who_src etc.)
* Filesystem metadata: inode, nlink, uid/owner, gid/group, mode (octal+symbolic), size_bytes (logical),
  disk_bytes (st_blocks*512 = real ZFS allocated, after compression), birthtime (statx), mtime, ctime, atime,
  extended attributes (xattrs_json), symlink target, statx attribute flags, device and ZFS dataset.
* Git repos / worktrees (a ".git" dir or file) are ONE entry: remote, branch, HEAD, last commit author/date/subject.
  Their insides are not listed. Noisy folders (node_modules, .venv, __pycache__, build, dist, target, .cache,
  vendor, CVS, .Trash*, ...) are one "collapsed" entry too. Junk files (.DS_Store, Thumbs.db, ._*, *.swp, *~, *.tmp) are skipped.
* ZFS: tables zfs_pools, zfs_datasets (every property from "zfs get all") and zfs_snapshots, refreshed on each scan.
* events: append-only audit log (database triggers reject UPDATE/DELETE). One event per created / removed /
  reappeared / annotated entry; a baseline import writes a single summary event, not one per file.

## Commands
    doclog roots [--json]                         configured roots and their databases
    doclog scan [--all] [--dry-run] [--json]      walk the primary root (or all roots); the first scan of a new catalogue is a baseline
    doclog index [--force]                        background scan of due roots plus search index refresh
    doclog watch                                  keep catalogues current from inotify events
    doclog forget <path> | --excluded [--dry-run] permanently delete entries and their history
    doclog scan --baseline                        force a baseline import (required once for 1.0-style catalogues)
    doclog add <path> --who Pictor --what "..." --why "..." --where <url|source> [--when 2026-12-01] [--notes ...]
    doclog annotate <path|id> --who ... --what ... --why ... [--where ...] [--notes ... | --add-note ...]
    doclog search <words...> [filters]            case-insensitive substring match over path/who/what/why/origin/notes/git text
    doclog list [--recent N] [filters]
    doclog show <path|id> [--json]                everything incl. filesystem/ZFS metadata and history
    doclog stats [--json]     doclog zfs [--refresh] [--all-props] [--json]
    doclog export [--format json|csv]     doclog events [--limit N]
Filters (search/list): --who --owner --kind file,dir,repo,worktree,symlink --ext pdf,txt --status active|removed|all
--since/--until (2026-12-01, 7d, 2w, 3mo, today; applies to --date-field added|birthtime|mtime|ctime|atime|seen)
--min-size 10M --max-size 2G --under Folder/Sub --dataset NAME --has-xattr --unannotated|--annotated
--sort added|birthtime|mtime|ctime|atime|size|disk|path|name|seen [--asc] --limit N --long --json.
Every read command takes --json for bots. Exit codes: 0 ok, 2 usage/data error, 3 database error.

## Examples
    doclog list --recent 20 --unannotated                  # what showed up lately that nobody explained
    doclog search myrepo --kind repo                      # where is that repo
    doclog list --kind file --min-size 1G --sort size      # biggest files
    doclog list --date-field birthtime --since 2026-12-06 --until 2026-12-06 --under Books
    doclog show Books --json
    doclog add ~/Documents/Books/foo.pdf --who alice --what "RF handbook" --why "antenna research" --where https://...
    doclog annotate 123 --why "for the antenna project"

## For bots
After creating a file or folder, run doclog add <path> --who <name> --what ... --why ... [--where ...].
Set DOCLOG_ACTOR=<name> for the audit log and optionally DOCLOG_WHO. Paths may be absolute or relative
to the root. Repos are picked up by scan; describe them with doclog annotate.

## Caveats
* "when_added" defaults to the birth time, which changes when files are copied. Use --date-field mtime then.
* Baseline who/what are guesses; "unannotated" means nobody confirmed them.
* Scans never follow symlinks below the root. Run big scans under: nice -n19 ionice -c3.
* Forgetting a path that is not excluded lasts only until the next scan.
* In 1.0-style catalogues, files excluded after indexing keep their entries unless doclog forget --force is used.

## License
Copyright (C) 2026 David Norris.
GPL-3.0-or-later: GNU General Public License version 3 or (at your option) any later version. See LICENSE.
