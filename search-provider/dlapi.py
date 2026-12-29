"""Search1 engine: merged results from every catalogue and from pluggable sources. Stdlib only."""
import argparse, hashlib, json, mimetypes, os, re, sqlite3, stat, subprocess, sys
import dlsearch as D

API_VERSION = 1
SYSTEM_SOURCES = "/usr/share/doclog/sources.d"
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_RECORDS = 5000
MAX_PAGE = 1000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
DIRS = ("dir", "repo", "worktree")
ICONS = {"image": "image-x-generic", "audio": "audio-x-generic", "video": "video-x-generic", "text": "text-x-generic"}


def data_home():
    v = os.environ.get("XDG_DATA_HOME", "")
    return v if os.path.isabs(v) else os.path.join(os.path.expanduser("~"), ".local/share")


def manifest_dirs():
    sysd = os.environ.get("DOCLOG_SOURCES_DIR")
    return [(sysd or SYSTEM_SOURCES, True), (os.path.join(data_home(), "doclog", "sources.d"), False)]


def legacy_install():
    """True while the packaged service must stay out of the way of a 1.0 user install."""
    here = os.path.dirname(os.path.realpath(__file__))
    if here != "/usr/lib/ammonite-doclog" and not os.environ.get("DOCLOG_PACKAGED"):
        return False
    return os.path.exists(os.path.join(data_home(), "dbus-1/services/org.local.DoclogSearchProvider.service"))


def read_file(path, limit, owners=None, strict=False):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY)
    with open(fd, "rb") as f:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode):
            raise ValueError("not a regular file")
        if owners is not None and (s.st_uid not in owners or s.st_mode & (0o022 if strict else 0o002)):
            raise ValueError("unsafe owner or mode")
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("too large")
    return raw.decode("utf-8")


def sig(path):
    try:
        s = os.lstat(path)
        return (s.st_ino, s.st_mtime_ns, s.st_size)
    except OSError:
        return None


def expand(p):
    home = os.path.expanduser("~")
    env = {"XDG_DATA_HOME": data_home(), "HOME": home,
           "XDG_CACHE_HOME": os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache")}
    p = re.sub(r"\$\{?([A-Z_]+)\}?", lambda m: env[m.group(1)], p)
    if p.startswith("~/"):
        p = home + p[1:]
    if not os.path.isabs(p):
        raise ValueError("data path must be absolute")
    return os.path.normpath(p)


def strs(v):
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ValueError("expected a list of strings")
    return v


def text(v, n=1024):
    return v[:n].replace("\0", "").encode("utf-8", "replace").decode() if isinstance(v, str) else ""


def icon_for(name, kind):
    if kind in DIRS:
        return "folder"
    t = mimetypes.guess_type(name)[0] or ""
    if t == "application/pdf":
        return "application-pdf"
    return ICONS.get(t.split("/")[0], "text-x-generic")


def spawn(argv):
    try:
        subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, ValueError):
        return False


def item(**kw):
    r = dict.fromkeys(("id", "source", "type", "title", "path", "description", "who", "what", "why", "origin", "icon"), "")
    r["score"] = 0.0
    r.update(kw)
    return r


class Source:
    def __init__(self, m, system):
        self.name = m["name"]
        if not isinstance(self.name, str) or not NAME_RE.match(self.name) or self.name == "doclog":
            raise ValueError("bad name")
        self.system = system
        self.format = m.get("format", "doclog-source")
        self.max_version = m.get("max_version", 1)
        self.types = strs(m.get("types", []))
        self.allow = strs(m.get("activate", []))
        self.placement = m.get("placement", "after-files")
        if not isinstance(self.max_version, int) or self.placement not in ("before-files", "after-files"):
            raise ValueError("bad manifest")
        self.data = expand(m["data"]) if "data" in m else os.path.join(data_home(), "doclog", "sources", self.name + ".json")
        self.sig, self.records, self.status = 0, {}, "missing"

    def load(self):
        s = sig(self.data)
        if s == self.sig:
            return self.records
        self.sig, self.records, self.status = s, {}, "missing"
        if s is None:
            return self.records
        try:
            doc = json.loads(read_file(self.data, MAX_SOURCE_BYTES))
            v = doc.get("version")
            if doc.get("format") != self.format or not isinstance(v, int) or v > self.max_version:
                raise ValueError("unsupported format")
            for r in doc["records"][:MAX_RECORDS]:
                if not isinstance(r, dict):
                    continue
                rid, typ, name = text(r.get("id"), 256), text(r.get("type"), 64), text(r.get("name"), 256)
                if not rid or not name or not typ or (self.types and typ not in self.types):
                    continue
                kw = r.get("keywords")
                kw = [text(k, 256) for k in kw[:64]] if isinstance(kw, list) else []
                argv = r.get("activate")
                ok = isinstance(argv, list) and 0 < len(argv) <= 32 and all(isinstance(x, str) and "\0" not in x for x in argv)
                key = self.name + ":" + rid
                self.records[key] = (item(id=key, source=self.name, type=typ, title=name, description=text(r.get("description")),
                                          icon=text(r.get("icon"), 256) or "text-x-generic"),
                                     [k.lower() for k in (kw or [name]) if k], list(argv) if ok and argv[0] in self.allow else None)
            self.status = "ok"
        except Exception:
            self.records, self.status = {}, "invalid"
        return self.records

    def activate(self, key):
        rec = self.load().get(key)
        if not rec or not rec[2]:
            return False
        argv = list(rec[2])
        if self.system and "/" not in argv[0]:
            # Commands named by a system manifest come from system directories only.
            for d in ("/usr/local/bin", "/usr/bin", "/bin"):
                if os.access(os.path.join(d, argv[0]), os.X_OK):
                    argv[0] = os.path.join(d, argv[0])
                    break
            else:
                return False
        return spawn(argv)


def load_sources():
    import tomllib
    out = {}
    for d, system in manifest_dirs():
        try:
            names = sorted(n for n in os.listdir(d) if n.endswith(".toml"))[:64]
        except OSError:
            continue
        real_sys = system and d == SYSTEM_SOURCES
        for n in names:
            try:
                m = tomllib.loads(read_file(os.path.join(d, n), 65536, (0,) if real_sys else (0, os.geteuid()), real_sys))
                if m.get("enabled", True) is False:
                    out.pop(m.get("name"), None)
                    continue
                s = Source(m, system)
                out[s.name] = s
            except Exception:
                continue
    return out


def root_key(root):
    return hashlib.sha256(os.fsencode(root)).hexdigest()[:10]


class Engine:
    def __init__(self, cli=None, budget_ms=None):
        self.cli = cli or D.load_doclog()
        self.s = D.Searcher(budget_ms, budget_ms) if budget_ms else D.Searcher()
        self.legacy = legacy_install()
        self.msig, self.srcs = None, {}
        self.opener = lambda p: spawn(["gio", "open", p])

    def on(self):
        if self.legacy:
            return False
        try:
            return self.cli.indexing_enabled()
        except Exception:
            return False

    def catalogues(self):
        if os.environ.get("DOCLOG_DB") or os.environ.get("DOCLOG_ROOT"):
            cats = [self.cli.resolve_catalogue(argparse.Namespace())]
        else:
            cats = self.cli.catalogues()
        return [[c["root"], os.path.abspath(c["db"])] for c in cats if os.path.isfile(c["db"])]

    def stale(self):
        if not self.on():
            return False
        try:
            cats = self.catalogues()
            c = self.s._connect()
            if c is None:
                return bool(cats)
            meta = dict(c.execute("SELECT k,v FROM meta").fetchall())
            if meta.get("sources") != json.dumps(cats):
                return True
            for i, (_, db) in enumerate(cats):
                src = D.open_src(db)
                top = src.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
                src.close()
                if str(top) != meta.get("last_event_id:%d" % i):
                    return True
        except Exception:
            return False
        return False

    def sources(self):
        cur = []
        for d, _ in manifest_dirs():
            try:
                cur.append((d, [(n, sig(os.path.join(d, n))) for n in sorted(os.listdir(d))]))
            except OSError:
                cur.append((d, None))
        if cur != self.msig:
            self.msig, self.srcs = cur, load_sources()
        return self.srcs

    def state(self):
        """Snapshot used to emit Changed."""
        st = {"doclog": sig(D.FTS)}
        for n, s in self.sources().items():
            st[n] = (s.data, sig(s.data))
        return st

    def _file(self, i, r):
        name, path, kind, who, why, what, origin = r
        root = self.s.root_of(i)
        if root is None:
            return None
        full = os.path.join(root, path)
        loc = D.tilde(os.path.dirname(full))
        extra = why or (what if what not in ("file", "dir") else "") or who
        return item(id="doclog:%s:%d" % (root_key(root), int(i[1:]) & ((1 << D.SLOT_BITS) - 1)), source="doclog",
                    type=kind, title=name, path=full, description=(loc + " \u2014 " + extra) if extra else loc,
                    who=who, what=what, why=why, origin=origin, icon=icon_for(name, kind))

    def _files(self, terms, n, types, under, who):
        filt = bool(types or under or who)
        ids = self.s.search(terms, MAX_PAGE if filt else n)
        rows = self.s.rows(ids, full=True)
        out = []
        for k, i in enumerate(ids):
            r = self._file(i, rows[i]) if i in rows else None
            if not r or (types and r["type"] not in types):
                continue
            if under and not (r["path"] == under or r["path"].startswith(under.rstrip("/") + "/")):
                continue
            if who and who not in r["who"].lower():
                continue
            r["score"] = 1000.0 - k
            out.append(r)
        return out

    def query(self, q, opts=None):
        o = opts or {}
        limit, offset = o.get("limit", 12), o.get("offset", 0)
        for v in (limit, offset):
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= MAX_PAGE:
                raise ValueError("limit and offset must be between 0 and %d" % MAX_PAGE)
        only, types = strs(o.get("sources", [])), strs(o.get("types", []))
        under, who = o.get("under", ""), o.get("who", "")
        if not isinstance(under, str) or not isinstance(who, str):
            raise ValueError("under and who must be strings")
        if under and not os.path.isabs(under):
            raise ValueError("under must be an absolute path")
        under = os.path.normpath(under) if under else ""
        terms = q[:1024].split()[:32]
        if not terms or not limit or not self.on():
            return []
        low = [t.lower() for t in terms]
        before, after = [], []
        if not (under or who):
            for s in self.sources().values():
                if only and s.name not in only:
                    continue
                for r, kw, _ in s.load().values():
                    if (types and r["type"] not in types) or not all(any(t in k for k in kw) for t in low):
                        continue
                    bonus = 1.0 if r["title"].lower().startswith(low[0]) else 0.0
                    if s.placement == "before-files":
                        before.append(dict(r, score=2000.0 + bonus))
                    else:
                        after.append(dict(r, score=-100.0 + bonus))
        files = []
        if not only or "doclog" in only:
            try:
                files = self._files(terms, min(offset + limit, MAX_PAGE), types, under, who.lower())
            except sqlite3.Error:
                files = []
        res = sorted(before, key=lambda r: -r["score"]) + files + sorted(after, key=lambda r: -r["score"])
        return res[offset:offset + limit]

    def get(self, key):
        if not self.on():
            return None
        src, _, rest = key.partition(":")
        if src != "doclog":
            s = self.sources().get(src)
            rec = s.load().get(key) if s else None
            return dict(rec[0]) if rec else None
        rk, _, num = rest.partition(":")
        if not (num.isascii() and num.isdigit() and len(num) < 13):
            return None
        try:
            if self.s._connect() is None:
                return None
            for slot, root in enumerate(self.s.roots):
                if root_key(root) == rk:
                    ids = ["%s%d" % (t, (slot << D.SLOT_BITS) | int(num)) for t in D.TABLES]
                    rows = self.s.rows(ids, full=True)
                    for i in ids:
                        if i in rows:
                            return self._file(i, rows[i])
        except sqlite3.Error:
            pass
        return None

    def activate(self, key):
        r = self.get(key)
        if not r:
            return False
        if r["source"] != "doclog":
            return self.sources()[r["source"]].activate(key)
        p = r["path"]
        while not os.path.exists(p) and p not in self.s.roots and len(p) > 1:
            p = os.path.dirname(p)
        return bool(self.opener(p))

    def list_sources(self):
        out = [{"name": "doclog", "status": "ok" if self.on() else "off", "placement": "files", "types": ["file", "dir", "repo", "worktree", "symlink"]}]
        for s in self.sources().values():
            s.load()
            out.append({"name": s.name, "status": s.status, "placement": s.placement, "types": s.types})
        return out
