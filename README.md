# doclog - who / what / why / where / when for ~/Documents

A local command-line catalogue of every file and folder under ~/Documents on Tower5810, usable by David
and by any bot. Pure Python 3 stdlib + SQLite (WAL, FTS5). No daemon, no dependencies.

* Source: ~/Documents/Grok_Automation/doclog/bin/doclog   (symlinked as ~/.local/bin/doclog)
* Database: ~/Documents/.doclog/doclog.db   (kept with the data, as David asked on Dec 11, 2026; override with DOCLOG_DB or --db).
  doclog scan never records .doclog or the active database file and its -wal/-shm/-journal sidecars, so the database does not log itself.
* Why-log: NOTES/why-log.md      Tests: python3 tests/test_doclog.py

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
    doclog scan --baseline [--dry-run] [--json]   first import of everything that exists (note: "Baseline import of existing ~/Documents")
    doclog scan [--dry-run] [--json]              later: record new items, mark vanished ones removed, refresh ZFS info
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
    doclog search ferrite --kind repo                      # where is that repo
    doclog list --kind file --min-size 1G --sort size      # biggest files
    doclog list --date-field birthtime --since 2026-12-06 --until 2026-12-06 --under Library
    doclog show Grok_Automation/doclog --json
    doclog add ~/Documents/Books/foo.pdf --who Shelly --what "RF handbook" --why "antenna research" --where https://...
    doclog annotate 123 --why "for the Ferrite codeplug work"

## For bots
Whenever you create a file or folder directly under ~/Documents that is not inside a git repo, run
doclog add <path> --who <your name> --what ... --why ... [--where ...]. Set DOCLOG_ACTOR=<your name> (audit log)
and optionally DOCLOG_WHO. Paths may be absolute or relative to ~/Documents. Use "doclog scan" to catch anything missed.
New repos are picked up by scan automatically; annotate them with doclog annotate.

## Caveats
* "when_added" = ZFS birthtime. Items copied by the Dec 6, 2026 ZFS Documents move or restored from ~/Archived on Dec 8
  got new birthtimes then; their mtime is usually the better "real" date. Search with --date-field mtime.
* Baseline who/what are guesses (repo author, file type); "unannotated" means nobody confirmed them.
* Scans never follow symlinks and never cross onto non-ZFS mounts. Always run big scans under: nice -n19 ionice -c3.
* No timer is installed; run doclog scan by hand (or add a systemd user timer later).

## License
Copyright (C) 2026 David Norris.
GPL-3.0-or-later: GNU General Public License version 3 or (at your option) any later version. See LICENSE.
