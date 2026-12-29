#!/usr/bin/env python3
"""Automated tests for doclog. Run: python3 tests/test_doclog.py   (uses temp dirs only)"""
import warnings; warnings.filterwarnings("ignore", category=ResourceWarning)
import json, os, shutil, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DOCLOG = os.path.join(os.path.dirname(HERE), "bin", "doclog")
# Keep the developer's own config and environment out of the tests.
for _k in [k for k in os.environ if k.startswith("DOCLOG_")]:
    del os.environ[_k]
_ISO = tempfile.mkdtemp(prefix="doclog-iso-")
os.environ.update(HOME=_ISO, XDG_CONFIG_HOME=_ISO + "/.config", XDG_DATA_HOME=_ISO + "/.local/share",
                  XDG_CACHE_HOME=_ISO + "/.cache", DOCLOG_SYSTEM_CONFIG=_ISO + "/none.toml")
import atexit; atexit.register(shutil.rmtree, _ISO, True)

GITENV = dict(os.environ, GIT_AUTHOR_NAME="Test Author", GIT_AUTHOR_EMAIL="t@example.com",
              GIT_COMMITTER_NAME="Test Author", GIT_COMMITTER_EMAIL="t@example.com")


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, env=GITENV, check=True, capture_output=True)


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="doclog-test-")
        cls.root = os.path.join(cls.tmp, "Documents")
        cls.db = os.path.join(cls.tmp, "state", "doclog.db")
        os.makedirs(cls.root)
        r = cls.root
        def w(rel, data="x"):
            p = os.path.join(r, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(data)
            return p
        w("Books/antenna handbook.pdf", "pdf" * 1000)
        w("Books/notes.txt", "hello")
        w("Photos/2026/trip.jpg", "jpg")
        w("Photos/.DS_Store"); w("Photos/._trip.jpg"); w("Photos/x.swp"); w("Photos/backup~"); w("Photos/t.tmp")
        w("webapp/node_modules/lib/index.js"); w("webapp/node_modules/lib/deep/a.js")
        w("webapp/src/app.js", "console.log(1)")
        w("proj/__pycache__/x.pyc"); w("proj/build/out.o"); w("proj/main.py", "print(1)")
        os.symlink("Books/notes.txt", os.path.join(r, "link-to-notes"))
        # git repo
        os.makedirs(os.path.join(r, "Grok_Automation/myrepo"))
        rp = os.path.join(r, "Grok_Automation/myrepo")
        git("init", "-q", "-b", "main", cwd=rp)
        w("Grok_Automation/myrepo/README.md", "hi"); w("Grok_Automation/myrepo/src/lib.rs", "fn main(){}")
        git("remote", "add", "origin", "https://example.com/acme/myrepo.git", cwd=rp)
        git("add", "-A", cwd=rp); git("commit", "-q", "-m", "first commit", cwd=rp)
        # git worktree
        git("worktree", "add", "-q", "-b", "feature", os.path.join(r, "Grok_Automation/myrepo-wt"), cwd=rp)
        os.makedirs(os.path.join(r, "empty-dir"))
        cls.base = cls.run_ok("scan", "--baseline", "--json")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def dl(cls, *args, input=None):
        env = dict(os.environ, DOCLOG_DB=cls.db, DOCLOG_ACTOR="tester")
        return subprocess.run([sys.executable, DOCLOG, *args, "--root", cls.root], capture_output=True, text=True, env=env, input=input)

    @classmethod
    def run_ok(cls, *args):
        r = cls.dl(*args)
        assert r.returncode == 0, (args, r.stdout, r.stderr)
        return json.loads(r.stdout) if "--json" in args else r.stdout

    def paths(self, *args):
        return {e["path"] for e in self.run_ok("list", "--json", "--limit", "1000", *args)}

    # ---- baseline
    def test_01_baseline_counts(self):
        s = self.base["stats"]
        self.assertEqual(s["repos"], 1)
        self.assertEqual(s["worktrees"], 1)
        self.assertEqual(s["skipped_junk"], 5)
        self.assertGreaterEqual(s["collapsed_noisy"], 3)  # node_modules, __pycache__, build
        self.assertEqual(s["new"], s["files"] + s["dirs"] + s["repos"] + s["worktrees"] + s["symlinks"] + s["other"])
        self.assertEqual(s["errors"], 0)

    def test_02_noisy_and_git_collapsed(self):
        p = self.paths("--status", "all")
        self.assertIn("webapp/node_modules", p)
        self.assertNotIn("webapp/node_modules/lib", p)
        self.assertNotIn("webapp/node_modules/lib/index.js", p)
        self.assertIn("proj/__pycache__", p); self.assertIn("proj/build", p)
        self.assertNotIn("proj/build/out.o", p)
        self.assertIn("Grok_Automation/myrepo", p)
        self.assertNotIn("Grok_Automation/myrepo/README.md", p)
        self.assertNotIn("Grok_Automation/myrepo/src", p)
        self.assertIn("Grok_Automation/myrepo-wt", p)
        self.assertIn("webapp/src/app.js", p)
        self.assertIn("link-to-notes", p); self.assertIn("empty-dir", p)

    def test_03_junk_skipped(self):
        p = self.paths("--status", "all")
        for j in ("Photos/.DS_Store", "Photos/._trip.jpg", "Photos/x.swp", "Photos/backup~", "Photos/t.tmp"):
            self.assertNotIn(j, p)
        self.assertIn("Photos/2026/trip.jpg", p)

    def test_04_git_metadata(self):
        e = self.run_ok("show", "Grok_Automation/myrepo", "--json")
        self.assertEqual(e["kind"], "repo")
        self.assertEqual(e["git"]["branch"], "main")
        self.assertEqual(e["git"]["remote"], "https://example.com/acme/myrepo.git")
        self.assertEqual(e["git"]["last_subject"], "first commit")
        self.assertEqual(e["git"]["last_author"], "Test Author")
        self.assertEqual(e["who"], "Test Author")
        self.assertEqual(e["origin"], "https://example.com/acme/myrepo.git")
        w = self.run_ok("show", "Grok_Automation/myrepo-wt", "--json")
        self.assertEqual(w["kind"], "worktree")
        self.assertEqual(w["git"]["branch"], "feature")

    def test_05_metadata_fields(self):
        e = self.run_ok("show", "Books/antenna handbook.pdf", "--json")
        for k in ("inode", "nlink", "uid", "owner", "gid", "group_name", "mode_octal", "mode_sym", "size_bytes", "disk_bytes",
                  "birthtime", "mtime", "ctime", "atime", "dev", "when_added"):
            self.assertIsNotNone(e[k], k)
        self.assertEqual(e["size_bytes"], 3000)
        self.assertEqual(e["kind"], "file")
        self.assertEqual(e["ext"], "pdf")
        self.assertEqual(e["notes"], "Baseline import of existing ~/Documents")
        self.assertEqual(e["when_src"], "birthtime")
        self.assertTrue(e["mode_sym"].startswith("-rw"))
        l = self.run_ok("show", "link-to-notes", "--json")
        self.assertEqual(l["kind"], "symlink"); self.assertEqual(l["link_target"], "Books/notes.txt")

    # ---- search / list
    def test_10_search_fts(self):
        self.assertEqual({e["path"] for e in self.run_ok("search", "handbook", "--json")}, {"Books/antenna handbook.pdf"})
        self.assertIn("Books/antenna handbook.pdf", {e["path"] for e in self.run_ok("search", "ANTENNA", "--json")})  # case-insens
        self.assertIn("Grok_Automation/myrepo", {e["path"] for e in self.run_ok("search", "first commit", "--json")})
        self.assertIn("Grok_Automation/myrepo", {e["path"] for e in self.run_ok("search", "acme", "--json")})
        self.assertIn("Photos/2026/trip.jpg", {e["path"] for e in self.run_ok("search", "tr", "--json")})  # short-token fallback
        self.assertEqual(self.run_ok("search", "nonexistentzzz", "--json"), [])
        out = self.run_ok("search", "handbook")
        self.assertIn("antenna handbook.pdf", out)

    def test_11_list_filters_and_sort(self):
        self.assertEqual(self.paths("--kind", "repo"), {"Grok_Automation/myrepo"})
        self.assertEqual(self.paths("--kind", "worktree"), {"Grok_Automation/myrepo-wt"})
        self.assertEqual(self.paths("--ext", "pdf"), {"Books/antenna handbook.pdf"})
        self.assertEqual(self.paths("--min-size", "2K", "--kind", "file"), {"Books/antenna handbook.pdf"})
        self.assertEqual(self.paths("--under", "Photos"), {"Photos", "Photos/2026", "Photos/2026/trip.jpg"})
        self.assertIn("Books/notes.txt", self.paths("--since", "1d"))
        self.assertEqual(self.paths("--since", "2999-01-01"), set())
        self.assertIn("Books/notes.txt", self.paths("--date-field", "mtime", "--until", "2999-01-01"))
        top = self.run_ok("list", "--json", "--sort", "size", "--kind", "file", "--limit", "1")
        self.assertEqual(top[0]["path"], "Books/antenna handbook.pdf")
        asc = self.run_ok("list", "--json", "--sort", "size", "--asc", "--kind", "file", "--limit", "1")
        self.assertLessEqual(asc[0]["size_bytes"], top[0]["size_bytes"])
        self.assertEqual(len(self.run_ok("list", "--recent", "3", "--json")), 3)
        self.assertIn("ID", self.run_ok("list", "--limit", "5"))

    # ---- add / annotate / events
    def test_20_add_annotate(self):
        p = os.path.join(self.root, "Books", "new-note.txt")
        open(p, "w").write("new")
        j = self.run_ok("add", p, "--who", "Pictor", "--what", "a test note", "--why", "testing add", "--where", "https://example.com/x", "--json")
        self.assertEqual(j["who"], "Pictor"); self.assertEqual(j["who_src"], "manual"); self.assertEqual(j["origin"], "https://example.com/x")
        self.assertIsNotNone(j["annotated_at"])
        self.assertIn("Books/new-note.txt", {e["path"] for e in self.run_ok("list", "--annotated", "--json")})
        self.assertNotIn("Books/new-note.txt", self.paths("--unannotated"))
        # annotate by path and by id
        a = self.run_ok("annotate", "Books/notes.txt", "--who", "David", "--why", "reading list", "--json")
        self.assertEqual(a["why"], "reading list")
        b = self.run_ok("annotate", str(a["id"]), "--add-note", "second line", "--json")
        self.assertIn("second line", b["notes"]); self.assertIn("Baseline import", b["notes"])
        s = self.run_ok("show", "Books/notes.txt", "--json")
        self.assertEqual([e["action"] for e in s["events"]].count("annotated"), 2)
        self.assertEqual(self.run_ok("search", "reading", "--json")[0]["path"], "Books/notes.txt")
        # manual annotation survives a rescan
        self.run_ok("scan", "--json")
        s = self.run_ok("show", "Books/notes.txt", "--json")
        self.assertEqual(s["who"], "David")
        # --when manual
        c = self.run_ok("annotate", "Books/notes.txt", "--when", "2020-01-02", "--json")
        self.assertTrue(c["when_added"].startswith("2020-01-02")); self.assertEqual(c["when_src"], "manual")
        # annotate unknown
        r = self.dl("annotate", "does/not/exist", "--who", "x")
        self.assertNotEqual(r.returncode, 0)
        r = self.dl("add", "nope-missing")
        self.assertNotEqual(r.returncode, 0)

    def test_21_add_repo(self):
        j = self.run_ok("add", "Grok_Automation/myrepo", "--why", "test repo", "--json")
        self.assertEqual(j["kind"], "repo"); self.assertEqual(j["git"]["head_short"], j["git"]["head"][:8])

    # ---- incremental scan / removal  (order matters: runs after the others)
    def test_30_scan_new_and_removed(self):
        r = self.root
        os.makedirs(os.path.join(r, "NewFolder"))
        open(os.path.join(r, "NewFolder", "a.txt"), "w").write("a")
        os.makedirs(os.path.join(r, "freshrepo")); git("init", "-q", cwd=os.path.join(r, "freshrepo"))
        open(os.path.join(r, "freshrepo", "f"), "w").write("f")
        os.remove(os.path.join(r, "Photos/2026/trip.jpg"))
        dry = self.run_ok("scan", "--dry-run", "--json")
        self.assertEqual(dry["stats"]["new"], 3); self.assertEqual(dry["stats"]["removed"], 1)
        self.assertNotIn("NewFolder", self.paths())   # dry-run wrote nothing
        res = self.run_ok("scan", "--json")
        s = res["stats"]
        self.assertEqual(s["new"], 3); self.assertEqual(s["removed"], 1)
        self.assertEqual(set(res["new_sample"]), {"NewFolder", "NewFolder/a.txt", "freshrepo"})
        self.assertEqual(res["removed_sample"], ["Photos/2026/trip.jpg"])
        self.assertIn("freshrepo", self.paths("--kind", "repo"))
        self.assertNotIn("freshrepo/f", self.paths("--status", "all"))
        self.assertIn("Photos/2026/trip.jpg", self.paths("--status", "removed"))
        self.assertNotIn("Photos/2026/trip.jpg", self.paths())
        ev = self.run_ok("show", "Photos/2026/trip.jpg", "--json")["events"]
        self.assertIn("removed", [e["action"] for e in ev])
        ev = self.run_ok("show", "NewFolder/a.txt", "--json")["events"]
        self.assertEqual(ev[0]["action"], "created"); self.assertEqual(ev[0]["actor"], "tester")
        # idempotent
        s2 = self.run_ok("scan", "--json")["stats"]
        self.assertEqual((s2["new"], s2["removed"], s2["changed"]), (0, 0, 0))
        # file reappears
        open(os.path.join(r, "Photos/2026/trip.jpg"), "w").write("back")
        s3 = self.run_ok("scan", "--json")["stats"]
        self.assertEqual(s3["reappeared"], 1)
        self.assertIn("Photos/2026/trip.jpg", self.paths())

    def test_31_new_commit_updates_repo(self):
        rp = os.path.join(self.root, "Grok_Automation/myrepo")
        open(os.path.join(rp, "more.txt"), "w").write("m")
        git("add", "-A", cwd=rp); git("commit", "-q", "-m", "second commit", cwd=rp)
        self.run_ok("scan", "--json")
        e = self.run_ok("show", "Grok_Automation/myrepo", "--json")
        self.assertEqual(e["git"]["last_subject"], "second commit")

    def test_32_scan_without_baseline_refused(self):
        env = dict(os.environ, DOCLOG_DB=os.path.join(self.tmp, "other.db"))
        r = subprocess.run([sys.executable, DOCLOG, "scan", "--root", self.root], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2); self.assertIn("baseline", r.stderr)

    def test_33_missing_root_does_not_mass_remove(self):
        env = dict(os.environ, DOCLOG_DB=self.db)
        r = subprocess.run([sys.executable, DOCLOG, "scan", "--root", os.path.join(self.tmp, "gone")], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertGreater(self.run_ok("stats", "--json")["active"], 10)

    # ---- stats / export / zfs / audit
    def test_40_stats(self):
        s = self.run_ok("stats", "--json")
        self.assertEqual(s["active"] + s["removed"], s["entries_total"])
        self.assertIn("repo", s["by_kind"]); self.assertGreater(s["events"], 0)
        self.assertIn("top_level", s); self.assertIn("zfs", s)
        self.assertIn("entries:", self.run_ok("stats"))

    def test_41_export(self):
        js = json.loads(self.run_ok("export", "--format", "json"))
        self.assertEqual(len(js), self.run_ok("stats", "--json")["entries_total"])
        csvtxt = self.run_ok("export", "--format", "csv")
        self.assertTrue(csvtxt.startswith("id,path,kind"))

    def test_42_events_append_only(self):
        import sqlite3
        c = sqlite3.connect(self.db)
        with self.assertRaises(sqlite3.DatabaseError):
            c.execute("UPDATE events SET actor='x'")
        with self.assertRaises(sqlite3.DatabaseError):
            c.execute("DELETE FROM events")
        c.rollback()
        mode = c.execute("PRAGMA journal_mode").fetchone()[0]
        c.close()
        self.assertEqual(mode, "wal")
        self.assertEqual(self.run_ok("events", "--json", "--limit", "3")[0]["actor"] in ("tester",), True)

    def test_43_zfs_command_runs(self):
        r = self.dl("zfs", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(set(d), {"pools", "datasets", "snapshots"})

    def test_44_xattrs_recorded(self):
        p = os.path.join(self.root, "Books/notes.txt")
        try:
            os.setxattr(p, "user.xdg.origin.url", b"https://example.org/dl/notes.txt")
        except OSError:
            self.skipTest("filesystem has no user xattrs")
        self.run_ok("scan", "--json")
        e = self.run_ok("show", "Books/notes.txt", "--json")
        self.assertEqual(e["xattrs"]["user.xdg.origin.url"], "https://example.org/dl/notes.txt")
        self.assertEqual(e["origin"], "https://example.org/dl/notes.txt")
        self.assertIn("Books/notes.txt", self.paths("--has-xattr"))

    # ---- DB kept inside the scanned root
    def test_50_db_inside_root_is_excluded(self):
        tmp = tempfile.mkdtemp(prefix="doclog-intest-")
        try:
            root = os.path.join(tmp, "Documents")
            os.makedirs(os.path.join(root, "Books"))
            with open(os.path.join(root, "Books", "a.txt"), "w") as f:
                f.write("a")
            def run(*args):
                env = dict(os.environ); env.pop("DOCLOG_DB", None)
                r = subprocess.run([sys.executable, DOCLOG, *args, "--root", root], capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 0, (args, r.stdout, r.stderr))
                return json.loads(r.stdout) if "--json" in args else r.stdout
            run("scan", "--baseline", "--json")
            db = os.path.join(root, ".doclog", "doclog.db")
            self.assertTrue(os.path.exists(db), "default DB should be <root>/.doclog/doclog.db")
            st = run("stats", "--json")
            self.assertEqual(st["db"], db)
            s1 = run("scan", "--json")["stats"]
            self.assertEqual((s1["new"], s1["removed"], s1["changed"]), (0, 0, 0))
            # write something, then rescan: still nothing from .doclog
            run("add", "Books/a.txt", "--who", "Pictor", "--why", "test", "--json")
            s2 = run("scan", "--json")["stats"]
            self.assertEqual((s2["new"], s2["removed"], s2["changed"]), (0, 0, 0))
            paths = {e["path"] for e in run("list", "--json", "--status", "all", "--limit", "1000")}
            self.assertFalse([p for p in paths if p == ".doclog" or p.startswith(".doclog/")], paths)
            self.assertEqual(paths, {"Books", "Books/a.txt"})
            # DB placed elsewhere inside the root: the file and sidecars are excluded too
            other = os.path.join(root, "Books", "custom.db")
            env = dict(os.environ, DOCLOG_DB=other)
            # putting the DB inside Books changed Books' own mtime once; settle that first
            for args in (["scan", "--baseline", "--json"], ["scan", "--json"], ["scan", "--json"], ["scan", "--json"]):
                r = subprocess.run([sys.executable, DOCLOG, *args, "--root", root], capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
                stt = json.loads(r.stdout)["stats"]
            # SQLite creates/removes its -wal/-shm files in that folder, so the folder's own mtime moves;
            # what matters is that nothing new appears and nothing is removed.
            self.assertEqual((stt["new"], stt["removed"]), (0, 0))
            r = subprocess.run([sys.executable, DOCLOG, "list", "--json", "--status", "all", "--limit", "1000", "--root", root],
                               capture_output=True, text=True, env=env)
            paths = {e["path"] for e in json.loads(r.stdout)}
            self.assertFalse([p for p in paths if "custom.db" in p or p.startswith(".doclog")], paths)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
