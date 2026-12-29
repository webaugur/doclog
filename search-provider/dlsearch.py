"""Shared code for the doclog GNOME Shell search provider (sidecar FTS5 index)."""
import argparse, importlib.machinery, importlib.util, json, os, re, shutil, sqlite3, sys, time
from urllib.parse import quote

HOME = os.path.expanduser("~")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache"), "doclog-search")
FTS = os.path.join(CACHE, "fts.db")
SCHEMA_VERSION = "2"
SLOT_BITS = 40  # rowid = slot << 40 | entry id, so the primary catalogue keeps its own ids


def doclog_bin():
    here = os.path.dirname(os.path.realpath(__file__))
    for p in (os.environ.get("DOCLOG_BIN"), os.path.join(here, "..", "bin", "doclog"), os.path.join(here, "doclog")):
        if p and os.path.isfile(p):
            return os.path.normpath(p)
    return shutil.which("doclog") or "/usr/bin/doclog"


def load_doclog():
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("doclog_cli", doclog_bin())
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


def sources():
    """[(root, db)] for every catalogue that exists, resolved by the same code as the CLI."""
    m = load_doclog()
    if os.environ.get("DOCLOG_DB") or os.environ.get("DOCLOG_ROOT"):
        cats = [m.resolve_catalogue(argparse.Namespace())]
    else:
        cats = m.catalogues()
    return [(c["root"], os.path.abspath(c["db"])) for c in cats if os.path.isfile(c["db"])]


def private_cache():
    """Keep the cache folder 0700 and its files 0600, also when an older version made them."""
    import stat
    s = os.lstat(CACHE)
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.geteuid():
        sys.exit("doclog: %s is not a directory owned by this user" % CACHE)
    if s.st_mode & 0o777 != 0o700:
        os.chmod(CACHE, 0o700)
    for name in ("lock", "fts.db", "fts.db-journal"):
        p = os.path.join(CACHE, name)
        try:
            s = os.lstat(p)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(s.st_mode):
            sys.exit("doclog: %s is not a regular file" % p)
        if s.st_mode & 0o777 != 0o600:
            os.chmod(p, 0o600)


def enabled():
    """The config's off switch. A broken config hides results rather than guessing."""
    try:
        return load_doclog().indexing_enabled()
    except Exception:
        return False


def tilde(p):
    return "~" + p[len(HOME):] if p == HOME or p.startswith(HOME + "/") else p


def ro_uri(p):
    return "file:%s?mode=ro" % quote(os.fsencode(p))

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


def open_src(path):
    c = sqlite3.connect(ro_uri(path), uri=True, timeout=10)
    c.execute("PRAGMA query_only=ON")
    return c


def tier_of(kind, who, why, what_src):
    if who or why or what_src == "manual" or kind in ("repo", "worktree"):
        return "A"
    if kind == "dir":
        return "B"
    return "C"


def fts_row(r, slot=0):
    """r = (id, path, name, kind, who, what, why, origin, notes, what_src)"""
    id_, path, name, kind, who, what, why, origin, notes, what_src = r
    id_ |= slot << SLOT_BITS
    indexed_what = what if what_src not in ("inferred", "") else ""
    if notes and notes.startswith("Baseline import"):
        notes = ""
    origin = ((origin or "") + " " + (notes or "")).strip()
    return tier_of(kind, who, why, what_src), (id_, name or os.path.basename(path), path, indexed_what, why, who, origin, kind, what)


def query_tokens(terms):
    toks = []
    for t in terms[:32]:
        toks += [x.lower()[:128] for x in TOKEN_RE.findall(t[:1024])]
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
        self.roots = []
        self.ver = None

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
            c = sqlite3.connect(ro_uri(FTS), uri=True, timeout=1.0, check_same_thread=False)
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA mmap_size=268435456")
            c.execute("PRAGMA temp_store=MEMORY")
            c.execute("PRAGMA cache_size=-32768")
            self.conn, self.sig = c, sig
            row = c.execute("SELECT v FROM meta WHERE k='sources'").fetchone()
            self.roots = [s[0] for s in json.loads(row[0])] if row else []
            self.cache.clear()
            self.ver = c.execute("PRAGMA data_version").fetchone()[0]
        else:
            # In-place (incremental) updates change data_version (doclog#1).
            ver = self.conn.execute("PRAGMA data_version").fetchone()[0]
            if ver != self.ver:
                self.ver = ver
                self.cache.clear()
        return self.conn

    def search(self, terms, limit=12):
        toks = query_tokens(terms)
        if not toks:
            return []
        c = self._connect()
        if c is None:
            return []
        key = (tuple(toks), limit)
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

    def rows(self, ids, full=False):
        c = self._connect()
        res = {}
        if c is None:
            return res
        for i in ids:
            t = TABLES.get(i[:1])
            if not t or not i[1:].isdigit():
                continue
            r = c.execute("SELECT name, path, kind, who, why, descr" + (", origin" if full else "") + " FROM " + t + " WHERE rowid=?", (int(i[1:]),)).fetchone()
            if r:
                res[i] = r
        return res

    def root_of(self, i):
        self._connect()
        slot = int(i[1:]) >> SLOT_BITS
        return self.roots[slot] if slot < len(self.roots) else None
