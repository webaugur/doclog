#!/usr/bin/env python3
"""Tests for the merged search sidecar. No D-Bus or desktop session is used."""
import os, subprocess, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_generalize import Base, REPO, load

SP = os.path.join(REPO, "search-provider")


class Provider(Base):
    def reindex(self):
        r = subprocess.run([sys.executable, os.path.join(SP, "doclog-search-reindex")], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def mod(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return load(os.path.join(SP, "dlsearch.py"), "dlsearch_t")

    def hits(self, q):
        s = self.mod().Searcher(budget_ms=5000, budget_files_ms=5000)
        ids = s.search([q])
        rows = s.rows(ids)
        return {os.path.join(s.root_of(i), rows[i][1]) for i in ids}

    def test_merge_and_refresh(self):
        self.assertIn("0 rows", self.reindex())
        a = self.w("Documents/zebra.txt"); b = self.w("Music/zebra.ogg")
        self.ok("scan", "--all")
        self.reindex()
        self.assertEqual(self.hits("zebra"), {a, b})
        c = self.w("Music/quokka.ogg")
        self.ok("add", c)
        self.assertIn("incremental: 1", self.reindex())
        self.assertEqual(self.hits("quokka"), {c})
        self.assertEqual(self.hits("zebra"), {a, b})

    def test_late_baseline(self):
        self.w("Documents/early.txt"); self.w("Documents/late.txt")
        self.ok("add", "early.txt")
        self.reindex()
        self.ok("scan")
        self.assertIn("full build", self.reindex())
        self.assertEqual(self.hits("late"), {self.h("Documents/late.txt")})

    def test_env_override(self):
        f = self.w("Elsewhere/walrus.txt")
        self.env.update(DOCLOG_ROOT=self.h("Elsewhere"), DOCLOG_DB=os.path.join(self.tmp, "x y#1.db"))
        self.ok("scan", "--baseline")
        self.reindex()
        self.assertEqual(self.hits("walrus"), {f})

    def test_no_fixed_home(self):
        for d, _, fs in os.walk(SP):
            for f in fs:
                if f.endswith(".pyc"):
                    continue
                with open(os.path.join(d, f)) as fh:
                    self.assertNotIn("/home/", fh.read(), f)


if __name__ == "__main__":
    unittest.main()
