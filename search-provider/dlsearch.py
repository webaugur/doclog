"""Shared code for the doclog GNOME Shell search provider (sidecar FTS5 index)."""
import os, re, sqlite3, time

HOME = os.path.expanduser("~")
DOCS = os.path.join(HOME, "Documents")
SRC = os.environ.get("DOCLOG_DB", os.path.join(DOCS, ".doclog", "doclog.db"))
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.join(HOME, ".cache")), "doclog-search")
FTS = os.path.join(CACHE, "fts.db")
SCHEMA_VERSION = "1"

# tier -> (table, score bonus; bm25 is negative, lower = better)
TIERS = (("A", -5.0), ("B", -1.5), ("C", 0.0))
TABLES = {"A": "hot", "B": "dirs", "C": "files"}

COLS = "name, path, what, why, who, origin, kind UNINDEXED, descr UNINDEXED"
BM25 = "bm25(%s, 10.0, 3.0, 4.0, 2.0, 2.0, 1.0)"

TOKEN_RE = re.compile(r"\w+", re.U)


def create_schema(c):
    for t in TABLES.values():
        c.execute("CREATE VIRTUAL TABLE %s USING fts5(%s, tokenize='unicode61 remove_diacritics 2', prefix='2 3')" % (t, COLS))
    c.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL)")


def open_src():
    c = sqlite3.connect("file:%s?mode=ro" % SRC, uri=True, timeout=10)
    c.execute("PRAGMA query_only=ON")
    return c


def tier_of(kind, who, why, what_src):
    if who or why or what_src == "manual" or kind in ("repo", "worktree"):
        return "A"
    if kind == "dir":
        return "B"
    return "C"


def fts_row(r):
    """r = (id, path, name, kind, who, what, why, origin, notes, what_src)"""
    id_, path, name, kind, who, what, why, origin, notes, what_src = r
    indexed_what = what if what_src not in ("inferred", "") else ""
    if notes and notes.startswith("Baseline import"):
        notes = ""
    origin = ((origin or "") + " " + (notes or "")).strip()
    return tier_of(kind, who, why, what_src), (id_, name or os.path.basename(path), path, indexed_what, why, who, origin, kind, what)


def query_tokens(terms):
    toks = []
    for t in terms:
        toks += [x.lower() for x in TOKEN_RE.findall(t)]
    if len(toks) > 1:
        toks = [t for t in toks if len(t) > 1] or toks
    toks = toks[:8]
    if sum(len(t) for t in toks) < 2:
        return []
    return toks


def match_expr(toks):
    return " ".join('"%s"*' % t for t in toks)


class Searcher:
    """Keeps one read-only connection open; reopens when fts.db is replaced."""

    def __init__(self, budget_ms=60, budget_files_ms=25):
        self.conn = None
        self.sig = None
        self.budget = budget_ms / 1000.0
        self.budget_files = budget_files_ms / 1000.0
        self.cache = {}

    def _connect(self):
        try:
            st = os.stat(FTS)
        except FileNotFoundError:
            self.conn = None
            return None
        sig = (st.st_ino, st.st_dev)
        if self.conn is None or sig != self.sig:
            if self.conn is not None:
                self.conn.close()
            c = sqlite3.connect("file:%s?mode=ro" % FTS, uri=True, timeout=1.0, check_same_thread=False)
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA mmap_size=268435456")
            c.execute("PRAGMA temp_store=MEMORY")
            c.execute("PRAGMA cache_size=-32768")
            self.conn, self.sig = c, sig
            self.cache.clear()
        return self.conn

    def search(self, terms, limit=12):
        toks = query_tokens(terms)
        if not toks:
            return []
        c = self._connect()
        if c is None:
            return []
        key = tuple(toks)
        if key in self.cache:
            return self.cache[key]
        expr = match_expr(toks)
        hits = []
        for tier, bonus in TIERS:
            t = TABLES[tier]
            budget = self.budget if tier != "C" else self.budget_files
            deadline = time.monotonic() + budget
            c.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 5000)
            try:
                rows = c.execute(
                    "SELECT rowid, " + (BM25 % t) + ", path FROM " + t + " WHERE " + t + " MATCH ? ORDER BY 2 LIMIT ?",
                    (expr, limit)).fetchall()
            except sqlite3.OperationalError:
                # ranking took too long (huge match set): fall back to unranked first hits
                c.set_progress_handler(None, 0)
                try:
                    rows = c.execute("SELECT rowid, 0.0, path FROM " + t + " WHERE " + t + " MATCH ? LIMIT ?", (expr, limit)).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            finally:
                c.set_progress_handler(None, 0)
            for rid, sc, path in rows:
                hits.append((sc + bonus + 0.02 * path.count("/"), "%s%d" % (tier, rid)))
        hits.sort()
        out = [h[1] for h in hits[:limit]]
        if len(self.cache) > 64:
            self.cache.clear()
        self.cache[key] = out
        return out

    def rows(self, ids):
        c = self._connect()
        res = {}
        if c is None:
            return res
        for i in ids:
            t = TABLES.get(i[:1])
            if not t or not i[1:].isdigit():
                continue
            r = c.execute("SELECT name, path, kind, who, why, descr FROM " + t + " WHERE rowid=?", (int(i[1:]),)).fetchone()
            if r:
                res[i] = r
        return res
