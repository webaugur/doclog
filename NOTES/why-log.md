# doclog why-log

## 2026-12-11 - created (Pictor, at David's request t51u/t52u)
David asked for a database that tracks every new file/folder added to Tower5810 ~/Documents with who/what/why/where/when,
usable by a human and bots, with git folders documented at folder level, later told us to import all existing files with
a note and keep all ZFS metadata.

Decision: SQLite (stdlib sqlite3, WAL, FTS5 trigram). Reasons: already on Tower (SQLite 3.46, Python 3.14), zero
dependencies; one file; concurrent readers while one writer (bots call add/annotate at random times); FTS5 gives
substring search over names/notes; triggers give an append-only audit log. Rejected: DuckDB (analytics engine, one writer
process holds the file, not installed, bad for many small writes); JSONL (no indexes, no search, no safe concurrent edits);
TinyDB/LMDB (key-value, no SQL/FTS, extra dependency); PostgreSQL (daemon, auth, overkill for one machine).

Choices:
* DB originally lived in ~/.local/share/doclog/, outside ~/Documents, so writing it never showed up as a new Documents file.

## 2026-12-11 - database moved under Documents (David, t54u)
David: "I would like to keep the database file under Documents with the data." Moved to ~/Documents/.doclog/doclog.db (default is now <root>/.doclog/doclog.db; DOCLOG_DB/--db still override). The old ~/.local/share/doclog was removed after the move. To keep it from logging itself, scan skips the .doclog folder and the active DB file plus its -wal/-shm/-journal sidecars. Side effect: a ZFS snapshot of Documents now includes the catalogue, and the DB sits in a hidden dot-folder so it stays out of ordinary listings.
* Walk does not follow symlinks, does not descend into repos or noisy folders (record the folder only).
* birthtime read with the statx(2) syscall via ctypes (Python os.stat has no st_birthtime on Linux, 3.14 included).
* ZFS dataset per entry comes from /proc/self/mountinfo (st_dev -> dataset); dataset/pool/snapshot properties via zfs get / zpool get (readable without root).
* Unchanged entries (same ctime/mtime/size/inode) get one tiny UPDATE per scan and no xattr read, so rescans are cheaper than the baseline.
* A scan that sees nothing never marks everything removed; a vanished path is only marked removed if it really is gone.
* Baseline writes one summary event instead of one per file; every later change is an individual event.
* No timer/cron installed yet (offered to David as optional).

## 2026-12-29 - published and generalized (Indiana, webaugur/ammonite#93, #94)
David chose a public webaugur/doclog so doclog can become Ammonite's search. Licensed GPL-3.0-or-later
to match Ammonite's components. Development happens in a separate clone (doclog-dev) because the live
commands are symlinks into the original checkout.
Kept the 1.0 rules for detected legacy catalogues and for ad-hoc --db/--root use, so existing scripts
and the original tests behave as before. Legacy databases get no new meta keys. New catalogues skip
hidden files by default, ahead of #95.

## 2026-12-29 - privacy hardening and background indexing (Indiana, webaugur/ammonite#95, #96)
A default-on indexer must not collect secrets, so new catalogues skip credential-like names and honor
.doclogignore. 1.0-style catalogues keep their rules; only git's ownership check and the refusal to
read FIFOs apply everywhere. All 161 repos in the one existing catalogue are owned by its user.
Commit details for new catalogues come through an empty git directory using alternates, which keeps
every repository's config out of git.
Forgetting blanks event contents instead of deleting events, so event ids keep rising. The summary
event makes the sidecar rebuild. Scans prune only unannotated excluded entries.
inotify was chosen because it works unprivileged on any folder. It is capped at a quarter of the
user's watch limit. The resident watcher is a separate unit because a timer-driven oneshot cannot
stay running. The timer fires hourly and the command applies the 6 h interval, so a baseline skipped
on battery is retried soon. Live detection is in code so config can override it.
Legacy catalogues are left out of background indexing until the planned migration opts them in.

- 2026-12-29: Minimal Search1 API (both Query/GetItem and Search/Get names), sources, doclog#1 fix and ammonite-doclog 1.1.0-1 for a quick test build; Manage API deferred.
