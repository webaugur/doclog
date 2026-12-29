#!/usr/bin/env python3
"""Tests for background indexing (webaugur/ammonite#96). No systemd units or desktop settings are used."""
import os, select, shutil, signal, subprocess, sys, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_generalize import Base, DOCLOG, REPO, load

FAST = "[index]\nrespect_gnome = false\ndebounce = 0\nmax_delay = 1\n"


class I(Base):
    def setUp(self):
        super().setUp()
        self.power = os.path.join(self.tmp, "power")
        os.mkdir(self.power)
        self.cmdline = os.path.join(self.tmp, "cmdline")
        self.boot("root=/dev/sda2 quiet")
        self.env.update(DOCLOG_POWER_SUPPLY=self.power, DOCLOG_CMDLINE=self.cmdline)
        self.conf(FAST)

    def boot(self, s):
        with open(self.cmdline, "w") as f:
            f.write(s + "\n")

    def supply(self, name, **kv):
        os.makedirs(os.path.join(self.power, name), exist_ok=True)
        for k, v in kv.items():
            with open(os.path.join(self.power, name, k), "w") as f:
                f.write(v + "\n")

    def run_ok(self, *args):
        r = self.dl(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stderr

    def mod(self):
        p = mock.patch.dict(os.environ, self.env, clear=True)
        p.start(); self.addCleanup(p.stop)
        return load(DOCLOG, "dl_i")

    def fts(self):
        return self.h(".cache/doclog-search/fts.db")


class Index(I):
    def test_baseline_then_interval(self):
        self.w("Documents/a.txt"); self.w("Music/b.ogg")
        self.assertEqual(self.run_ok("index").count("scanned"), 2)
        self.assertTrue(os.path.isfile(self.fts()))
        self.assertEqual(self.ok("events", "--json")[0]["action"], "baseline")
        self.assertNotIn("scanned", self.run_ok("index"))
        self.assertEqual(self.run_ok("index", "--force").count("scanned"), 2)

    def test_battery(self):
        self.w("Documents/a.txt")
        self.supply("BAT0", type="Battery", status="Discharging")
        self.supply("AC", type="Mains", online="0")
        self.assertIn("battery", self.run_ok("index"))
        self.assertFalse(os.path.exists(self.fts()))
        self.supply("AC", online="1")
        self.assertIn("scanned", self.run_ok("index"))
        self.supply("AC", online="0")
        self.assertIn("scanned", self.run_ok("index", "--force"))
        self.conf(FAST + "on_battery = false\n")
        self.assertIn("postponing", self.run_ok("index", "--force"))

    def test_peripheral_battery_ignored(self):
        self.supply("hid", type="Battery", status="Discharging", scope="Device")
        self.assertFalse(self.mod().on_battery())

    def test_gates(self):
        self.w("Documents/a.txt")
        self.boot("root=live:CDLABEL=X rd.live.image")
        self.assertIn("Live", self.run_ok("index"))
        self.assertIn("Live", self.run_ok("watch"))
        self.conf(FAST + "live = true\n")
        self.assertIn("scanned", self.run_ok("index"))
        self.boot("quiet")
        self.conf("enabled = false\n" + FAST)
        self.assertIn("turned off", self.run_ok("index"))
        self.conf("[index]\nenabled = false\n")
        self.assertIn("turned off", self.run_ok("watch"))
        self.conf("[index]\ndebounce = -1\n")
        self.assertEqual(self.dl("index").returncode, 2)

    def test_gnome_setting(self):
        self.w("Documents/a.txt")
        self.conf("")
        b = os.path.join(self.tmp, "bin"); os.mkdir(b)
        g = os.path.join(b, "gsettings")
        self.env["PATH"] = b + ":" + self.env["PATH"]
        for ext, off in (("true", "@as []"), ("false", "['com.webaugur.Doclog.desktop']")):
            with open(g, "w") as f:
                f.write('#!/bin/sh\ncase "$3" in disable-external) echo %s;; *) echo "%s";; esac\n' % (ext, off))
            os.chmod(g, 0o755)
            self.assertIn("GNOME", self.run_ok("index"))

    def test_system_users(self):
        m = self.mod()
        self.assertTrue(m.system_user(0)); self.assertTrue(m.system_user(65534)); self.assertFalse(m.system_user(1500))
        with mock.patch.object(m, "system_user", return_value=True):
            self.assertIn("root", m.index_blocked(m.index_settings()))

    def test_legacy_left_alone(self):
        self.w("Documents/a.txt")
        self.conf('roots = [{path = "~/Documents", db = "~/Documents/.doclog/doclog.db", rules = "legacy"}]\n' + FAST)
        self.ok("scan", "--baseline", "--no-zfs")
        self.assertIn("no roots", self.run_ok("index", "--force"))
        self.assertFalse(os.path.exists(self.h(".local/share/doclog")))
        self.conf('roots = [{path = "~/Documents", db = "~/Documents/.doclog/doclog.db", rules = "legacy"}]\n'
                  + FAST + "legacy = true\n[scan]\nzfs = false\n")
        self.assertIn("scanned", self.run_ok("index", "--force"))

    def test_units(self):
        for u in ("doclog-index.service", "doclog-watch.service", "doclog-index.timer"):
            with open(os.path.join(REPO, "systemd", u)) as f:
                t = f.read()
            self.assertIn("ConditionUser=!@system", t)
            if u.endswith(".service"):
                for k in ("Nice=19", "IOSchedulingClass=idle", "CPUWeight=", "UMask=0077"):
                    self.assertIn(k, t)


class Incremental(I):
    def setUp(self):
        super().setUp()
        self.w("Documents/a.txt"); self.w("Documents/d/e/b.txt"); self.w("Documents/repo/.git/HEAD", "")
        self.ok("scan")
        self.m = self.mod()
        self.cat = self.m.catalogues()[0]

    def upd(self, *rels):
        return self.m.update_dirs(self.cat, rels)

    def test_changes(self):
        self.w("Documents/new/deep/c.txt"); os.unlink(self.h("Documents/d/e/b.txt"))
        s, walked = self.upd("", "d/e")
        self.assertEqual((s["new"], s["removed"]), (3, 1))
        self.assertEqual(set(walked), {"", "new", "new/deep", "d/e"})
        shutil.rmtree(self.h("Documents/new"))
        self.assertEqual(self.upd("new/deep")[0]["removed"], 3)
        self.assertEqual(self.paths(), {"a.txt", "d", "d/e", "repo"})

    def test_repo_and_ignore(self):
        self.w("Documents/repo/inside.txt")
        self.upd("repo")
        self.assertNotIn("repo/inside.txt", self.paths())
        self.w("Documents/d/.doclogignore")
        self.assertEqual(self.upd("d")[0]["forgotten"], 3)
        self.assertEqual(self.paths(), {"a.txt", "repo"})

    def watcher(self, **kw):
        ino = self.m.Inotify(); self.addCleanup(ino.close)
        w = self.m.Watcher(dict(self.m.index_settings(), **kw), [self.cat], ino)
        w.setup()
        return w

    def test_watcher(self):
        w = self.watcher()
        self.assertEqual(set(w.by_rel), {(0, ""), (0, "d"), (0, "d/e")})
        self.w("Documents/.hidden"); self.w("Documents/x.swp")
        w.handle(w.ino.read()); self.assertFalse(w.pending())
        self.w("Documents/n/f.txt")
        w.handle(w.ino.read()); w.flush()
        self.assertIn("n/f.txt", self.paths()); self.assertIn((0, "n"), w.by_rel)
        self.assertFalse(w.pending())
        os.rename(self.h("Documents/n"), self.h("Documents/m"))
        w.handle(w.ino.read()); w.flush()
        self.assertIn("m/f.txt", self.paths()); self.assertNotIn("n/f.txt", self.paths())
        self.assertIn((0, "m"), w.by_rel); self.assertNotIn((0, "n"), w.by_rel)
        self.w("Documents/m/g.txt")
        w.handle(w.ino.read()); self.assertEqual(w.dirty, {0: {"m"}})

    def test_budget_and_overflow(self):
        w = self.watcher(max_watches=2)
        self.assertTrue(w.exhausted); self.assertEqual(set(w.by_rel), {(0, ""), (0, "d")})
        self.w("Documents/d/e/late.txt")
        w.handle([(-1, self.m.IN_Q_OVERFLOW, "")]); w.flush()
        self.assertIn("d/e/late.txt", self.paths())

    def test_watch_process(self):
        p = subprocess.Popen([sys.executable, DOCLOG, "watch", "--max-batches", "1"], env=self.env,
                             stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        self.assertTrue(select.select([p.stderr], [], [], 20)[0])
        self.assertIn("watching 3", p.stderr.readline())
        self.w("Documents/d/live.txt")
        _, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("d/live.txt", self.paths())
        self.assertTrue(os.path.isfile(self.fts()))


if __name__ == "__main__":
    unittest.main()
