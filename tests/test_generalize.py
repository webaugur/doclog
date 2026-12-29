#!/usr/bin/env python3
"""Tests for config, roots, scan rules and 1.0 compatibility. Everything lives in a temp HOME."""
import importlib.machinery, importlib.util, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DOCLOG = os.path.join(REPO, "bin", "doclog")


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="doclog-cfg-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCLOG_", "XDG_"))}
        self.env.update(HOME=self.home, USER="tester", DOCLOG_SYSTEM_CONFIG=os.path.join(self.tmp, "sys.toml"),
                        PYTHONDONTWRITEBYTECODE="1")

    def w(self, rel, data="x"):
        p = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(data)
        return p

    def conf(self, text):
        self.w(".config/doclog/config.toml", text)

    def sysconf(self, text):
        with open(self.env["DOCLOG_SYSTEM_CONFIG"], "w") as f:
            f.write(text)

    def dl(self, *args, cwd=None, **env):
        return subprocess.run([sys.executable, DOCLOG, *args], capture_output=True, text=True,
                              env=dict(self.env, **env), cwd=cwd or self.tmp)

    def ok(self, *args, **kw):
        r = self.dl(*args, **kw)
        self.assertEqual(r.returncode, 0, (args, r.stdout, r.stderr))
        return json.loads(r.stdout) if "--json" in args else r.stdout

    def h(self, rel):
        return os.path.join(self.home, rel)

    def roots(self):
        return [r["root"] for r in self.ok("roots", "--json")]

    def paths(self, *args):
        return {e["path"] for e in self.ok("list", "--json", "--limit", "100", *args)}


class Roots(Base):
    def test_default_roots_and_location(self):
        self.w("Documents/a.txt"); self.w("Music/b.ogg")
        rs = self.ok("roots", "--json")
        self.assertEqual([r["root"] for r in rs], [self.h("Documents"), self.h("Music")])
        self.assertTrue(rs[0]["primary"])
        self.assertFalse(rs[0]["exists"])
        self.assertNotEqual(rs[0]["db"], rs[1]["db"])
        self.assertTrue(rs[0]["db"].startswith(self.h(".local/share/doclog/")))
        self.ok("scan")
        self.assertEqual(os.stat(rs[0]["db"]).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(rs[0]["db"])).st_mode & 0o777, 0o700)
        self.assertFalse(os.path.exists(self.h("Documents/.doclog")))

    def test_xdg_dirs(self):
        self.w("cfg/user-dirs.dirs", 'XDG_DOCUMENTS_DIR="$HOME/Dokumente"\nXDG_DESKTOP_DIR="$HOME/"\n'
                                     'XDG_MUSIC_DIR="$HOME/Musik"\n')
        self.w("Dokumente/a"); self.w("Musik/b"); self.w("Desktop/c")
        self.env.update(XDG_CONFIG_HOME=self.h("cfg"), XDG_DATA_HOME=self.h("data"))
        rs = self.ok("roots", "--json")
        self.assertEqual([r["root"] for r in rs], [self.h("Dokumente"), self.h("Musik")])
        self.assertTrue(rs[0]["db"].startswith(self.h("data/doclog/")))

    def test_absolute_path_selects_root(self):
        self.w("Documents/a.txt"); b = self.w("Music/b.ogg")
        self.ok("add", b, "--why", "song")
        self.assertEqual(self.ok("show", b, "--json")["path"], "b.ogg")
        self.assertEqual(self.paths(), set())
        self.assertEqual(self.paths("--root", self.h("Music")), {"b.ogg"})
        self.ok("annotate", "b.ogg", "--what", "tune", cwd=self.h("Music"))
        self.assertEqual(self.ok("show", b, "--json")["what"], "tune")

    def test_scan_all_and_auto_baseline(self):
        self.w("Documents/a.txt"); self.w("Music/b.ogg")
        out = self.ok("scan", "--all", "--json")
        self.assertEqual([o["stats"]["baseline"] for o in out], [True, True])
        self.assertEqual(self.ok("show", self.h("Music/b.ogg"), "--json")["notes"], "Baseline import of existing ~/Music")
        self.assertEqual([o["stats"]["baseline"] for o in self.ok("scan", "--all", "--json")], [False, False])
        self.assertEqual(self.dl("scan", "--all", "--root", self.h("Music")).returncode, 2)

    def test_nested_and_symlinked_roots(self):
        self.w("Work/a.txt"); self.w("Work/Inner/b.txt"); self.w("real/c.txt")
        os.symlink(self.h("real"), self.h("Link"))
        self.conf('roots = ["~/Work", "~/Work/Inner", "~/Link"]\n')
        self.ok("scan", "--all")
        self.assertEqual(self.paths(), {"a.txt"})
        self.assertEqual(self.ok("show", self.h("Work/Inner/b.txt"), "--json")["path"], "b.txt")
        self.assertEqual(self.paths("--root", self.h("Link")), {"c.txt"})

    def test_db_refuses_other_root(self):
        self.w("A/x"); self.w("B/y")
        db = self.h("shared.db")
        self.conf('roots = [{path = "~/A", db = "%s"}]\n' % db)
        self.ok("scan")
        self.conf('roots = [{path = "~/B", db = "%s"}]\n' % db)
        r = self.dl("scan")
        self.assertEqual(r.returncode, 2); self.assertIn("belongs to", r.stderr)

    def test_missing_root(self):
        r = self.dl("scan")
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(self.h(".local/share/doclog")))


class Config(Base):
    def test_precedence(self):
        for d in "ABCD":
            self.w(d + "/f")
        self.sysconf('roots = ["~/A"]\nactor = "sys"\n[scan]\nzfs = false\nbatch_size = 7\n')
        self.assertEqual(self.roots(), [self.h("A")])
        self.conf('roots = ["~/B"]\nactor = "usr"\nwho = "cfgwho"\n[scan]\nbatch_size = 9\n')
        r = self.ok("roots", "--json")[0]
        self.assertEqual((r["root"], r["scan"]["zfs"], r["scan"]["batch_size"]), (self.h("B"), False, 9))
        self.assertEqual(self.ok("stats", "--json", DOCLOG_ROOT=self.h("C"))["root"], self.h("C"))
        self.assertEqual(self.ok("stats", "--json", "--root", self.h("D"), DOCLOG_ROOT=self.h("C"))["root"], self.h("D"))
        e = self.ok("add", "f", "--json")
        self.assertEqual((e["added_by"], e["who"]), ("usr", "cfgwho"))
        self.ok("add", "f", DOCLOG_ACTOR="envactor", DOCLOG_WHO="envwho")
        self.assertEqual(self.ok("show", "f", "--json")["who"], "envwho")
        self.ok("add", "f", "--actor", "flag", DOCLOG_ACTOR="envactor")
        self.assertEqual({x["actor"] for x in self.ok("events", "--json")}, {"usr", "envactor", "flag"})

    def test_bad_config(self):
        for text in ("roots = [", 'rootz = []', 'roots = "~/A"', '[scan]\nmounts = "maybe"', 'roots = ["rel"]'):
            self.conf(text)
            r = self.dl("roots")
            self.assertEqual(r.returncode, 2, text)
            self.assertTrue(r.stderr.startswith("doclog:"), r.stderr)

    def test_extra_roots(self):
        self.w("Documents/a"); self.w("Proj/b")
        self.conf('extra_roots = ["~/Proj"]\n')
        self.assertEqual(self.roots(), [self.h("Documents"), self.h("Proj")])


class ScanRules(Base):
    def tree(self):
        for f in ("keep.txt", ".hidden", ".dot/x", "img.iso", "Private/x", "Sub/Private/y", "Cache1/z"):
            self.w("Documents/" + f)

    def test_exclusions(self):
        self.tree()
        self.conf('[scan]\nexclude = ["*.iso", "/Private"]\ncollapse = ["Cache*"]\nzfs = false\nbatch_size = 1\n')
        s = self.ok("scan", "--json")["stats"]
        self.assertEqual(s["skipped_excluded"], 4)
        self.assertIsNone(s["zfs"])
        self.assertEqual(self.paths(), {"keep.txt", "Sub", "Sub/Private", "Sub/Private/y", "Cache1"})

    def test_hidden_opt_in(self):
        self.tree()
        self.conf('[scan]\nhidden = true\n')
        self.ok("scan")
        self.assertIn(".dot/x", self.paths())

    def test_mount_rules(self):
        m = load(DOCLOG, "doclog_mod")
        def crosses(mode, fs):
            w = m.Walker(None, self.tmp, rules=dict(m.RULES["default"], mounts=mode))
            return w.crosses((fs, "src", "/mnt") if fs else None)
        self.assertTrue(crosses("zfs", "zfs")); self.assertFalse(crosses("zfs", "ext4"))
        self.assertFalse(crosses("none", "zfs")); self.assertTrue(crosses("all", "ext4"))
        self.assertFalse(crosses("zfs", None))

    def test_interrupted_baseline_resumes(self):
        self.w("Documents/a")
        db = self.ok("stats", "--json")["db"]
        c = sqlite3.connect(db)
        c.execute("INSERT INTO scans(started, root, baseline) VALUES (1, ?, 1)", (self.h("Documents"),))
        c.commit(); c.close()
        self.assertTrue(self.ok("scan", "--json")["stats"]["baseline"])


class Compat(Base):
    """A small database produced by doclog 1.0.0, restored into a temp HOME."""
    def setUp(self):
        super().setUp()
        with open(os.path.join(HERE, "compat-1.0.json")) as f:
            self.fx = json.load(f)
        self.w("Documents/Notes/alpha.txt", "hello"); self.w("Documents/beta.md", "hello")
        self.w("Music/other.ogg")
        self.root = self.h("Documents")
        master = os.path.join(self.tmp, "master.db")
        c = sqlite3.connect(master)
        for name, sql in self.fx["schema"].items():
            if not name.startswith("entries_fts_"):
                c.execute(sql)
        for tb, rows in self.fx["rows"].items():
            for r in rows:
                vals = [v.replace("/ROOT", self.root) if isinstance(v, str) else v for v in r.values()]
                c.execute("INSERT INTO %s(%s) VALUES(%s)" % (tb, ",".join(r), ",".join("?" * len(r))), vals)
        c.commit(); c.close()
        self.db = self.h("Documents/.doclog/doclog.db")
        os.makedirs(os.path.dirname(self.db))
        shutil.copy(master, self.db)

    def ids(self):
        return {e["path"]: e["id"] for e in self.ok("list", "--json", "--status", "all")}

    def test_legacy_detected_in_place(self):
        rs = self.ok("roots", "--json")
        self.assertEqual([(r["root"], r["db"], r["rules"]) for r in rs], [(self.root, self.db, "legacy")])
        before = {r["path"]: r["id"] for r in self.fx["rows"]["entries"]}
        self.assertEqual(self.ids(), before)
        self.ok("scan", "--no-zfs")
        self.assertEqual(self.ids(), before)
        self.assertEqual(self.ok("show", "Notes/alpha.txt", "--json")["why"], "compat")
        self.assertEqual(self.ok("search", "sample", "--json")[0]["path"], "Notes/alpha.txt")

    def test_pinned_legacy_config(self):
        self.conf('roots = [{path = "~/Documents", db = "~/Documents/.doclog/doclog.db", rules = "legacy"}]\n')
        self.assertEqual(self.ok("stats", "--json")["db"], self.db)
        self.w("Documents/.dotfile")
        self.ok("scan", "--no-zfs")
        self.assertIn(".dotfile", self.paths())

    def test_schema_and_json_keys(self):
        k = self.fx["keys"]
        scan = self.ok("scan", "--no-zfs", "--json")
        got = {"scan": scan, "scan_stats": scan["stats"], "add": self.ok("add", "beta.md", "--json"),
               "show": self.ok("show", "beta.md", "--json"), "list": self.ok("list", "--json")[0],
               "stats": self.ok("stats", "--json"), "events": self.ok("events", "--json")[0]}
        for name, keys in k.items():
            self.assertEqual(set(keys) - set(got[name]), set(), name)
        c = sqlite3.connect(self.db)
        self.assertEqual(dict(c.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL")), self.fx["schema"])
        self.assertEqual({r[0] for r in c.execute("SELECT k FROM meta")}, {r["k"] for r in self.fx["rows"]["meta"]})
        c.close()

    def test_env_vars_and_exit_codes(self):
        copy = os.path.join(self.tmp, "copy.db")
        shutil.copy(self.db, copy)
        env = dict(DOCLOG_DB=copy, DOCLOG_ROOT=self.root, DOCLOG_ACTOR="bot", DOCLOG_WHO="botwho")
        e = self.ok("add", "beta.md", "--json", **env)
        self.assertEqual(e["who"], "botwho")
        self.assertEqual(self.ok("events", "--json", **env)[0]["actor"], "bot")
        self.assertEqual(self.ok("show", "beta.md", "--json")["who"], "")
        self.assertEqual(self.dl("show", "nope").returncode, 2)
        self.assertEqual(self.dl("stats", "--db", self.tmp).returncode, 3)


if __name__ == "__main__":
    unittest.main()
