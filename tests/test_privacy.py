#!/usr/bin/env python3
"""Tests for privacy and hardening (webaugur/ammonite#95). Everything lives in a temp HOME."""
import json, os, shutil, socket, sqlite3, subprocess, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_generalize import Base, DOCLOG, REPO, load

GITENV = dict(os.environ, GIT_AUTHOR_NAME="Test Author", GIT_AUTHOR_EMAIL="t@example.com",
              GIT_COMMITTER_NAME="Test Author", GIT_COMMITTER_EMAIL="t@example.com",
              GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, env=GITENV, check=True, capture_output=True)


def mode(p):
    return os.stat(p).st_mode & 0o777


class P(Base):
    def db(self):
        return self.ok("roots", "--json")[0]["db"]

    def sql(self, q, *args):
        c = sqlite3.connect(self.db())
        try:
            return c.execute(q, args).fetchall()
        finally:
            c.close()

    def repo(self, rel="Documents/proj", remote="https://bob:hunter2@example.com/acme/proj.git?token=abc"):
        p = self.h(rel)
        os.makedirs(p)
        git(p, "init", "-q", "-b", "main")
        git(p, "remote", "add", "origin", remote)
        git(p, "commit", "-q", "--allow-empty", "-m", "first commit")
        return p


class Exclusions(P):
    BAD = [".ssh/known_hosts", ".gnupg/pubring.kbx", ".password-store/bank.gpg", ".env", "prod.env", ".env.local",
           "server.pem", "vault.kdbx", "id_ed25519", "credentials.json", "Passwords.csv", "github-recovery-codes.txt",
           "backup/keyrings/login.keyring", "backup/google-chrome/Default/History", "backup/.git-credentials",
           "backup/.cache/blob", "backup/caches/blob", "prod.tfstate", "client_secret_1.json"]

    def test_private_names_even_with_hidden(self):
        for f in self.BAD + ["report.pdf", "keynote notes.txt", "monkey.txt"]:
            self.w("Documents/" + f)
        for conf in ("", "[scan]\nhidden = true\n"):
            self.conf(conf)
            self.ok("scan")
            self.assertEqual(self.paths(), {"report.pdf", "keynote notes.txt", "monkey.txt", "backup"})

    def test_markers(self):
        self.w("Documents/ok.txt")
        self.w("Documents/Mine/.doclogignore"); self.w("Documents/Mine/a.txt")
        self.w("Documents/ff/logins.json"); self.w("Documents/ff/places.sqlite")
        self.w("Documents/c/CACHEDIR.TAG"); self.w("Documents/c/x")
        self.ok("scan")
        self.assertEqual(self.paths(), {"ok.txt"})
        self.w("Documents/.doclogignore")
        self.ok("scan")
        self.assertEqual(self.paths(), set())

    def test_opt_out_keeps_marker(self):
        self.w("Documents/talk.key"); self.w("Documents/Mine/.doclogignore")
        self.conf("[scan]\nprivacy = false\n")
        self.ok("scan")
        self.assertEqual(self.paths(), {"talk.key"})

    def test_private_root_refused(self):
        self.w(".ssh/config")
        self.conf('roots = ["~/.ssh"]\n')
        r = self.dl("scan")
        self.assertEqual(r.returncode, 2); self.assertIn("private", r.stderr)

    def test_add_respects_rules(self):
        k = self.w("Documents/a.pem"); self.w("out/x.txt")
        os.symlink(self.h("out"), self.h("Documents/link"))
        self.assertEqual(self.dl("add", k).returncode, 2)
        self.assertEqual(self.dl("add", "link/x.txt").returncode, 2)

    def test_legacy_unchanged(self):
        self.w("Old/a.pem"); self.w("Old/.env")
        os.mkfifo(self.h("Old/pipe"))
        args = ("--root", self.h("Old"))
        s = self.ok("scan", "--baseline", "--no-zfs", "--json", *args)["stats"]
        self.assertNotIn("forgotten", s)
        self.assertEqual(self.paths(*args), {"a.pem", ".env", "pipe"})
        self.assertEqual(self.dl("forget", "a.pem", *args).returncode, 2)
        self.ok("forget", "a.pem", "--force", *args)
        self.assertEqual(self.paths(*args), {".env", "pipe"})


class Filesystem(P):
    def test_symlinks_and_special_files(self):
        self.w("Documents/d/a.txt"); self.w(".ssh/id_rsa")
        os.symlink("..", self.h("Documents/d/loop"))
        os.symlink("self", self.h("Documents/self"))
        os.symlink(self.h(".ssh/id_rsa"), self.h("Documents/innocent"))
        os.mkfifo(self.h("Documents/pipe"))
        with open(os.path.join(os.fsencode(self.h("Documents")), b"bad\xff"), "w"):
            pass
        s = socket.socket(socket.AF_UNIX)
        cwd = os.getcwd()
        os.chdir(self.h("Documents"))
        try:
            s.bind("sock")
        finally:
            os.chdir(cwd); s.close()
        self.ok("scan")
        self.assertEqual(self.paths(), {"d", "d/a.txt", "d/loop", "self", "innocent"})
        self.assertEqual(self.ok("show", "innocent", "--json")["link_target"], "")

    def test_xattr_allowlist(self):
        f = self.w("Documents/a.txt")
        try:
            os.setxattr(f, "user.xdg.tags", b"blue")
            os.setxattr(f, "user.xdg.origin.url", b"https://u:pw@example.org/a?sig=1")
            os.setxattr(f, "user.other", b"nope")
        except OSError:
            self.skipTest("no user xattrs here")
        self.ok("scan")
        e = self.ok("show", "a.txt", "--json")
        self.assertEqual(e["xattrs"], {"user.xdg.tags": "blue"})
        self.assertEqual(e["origin"], "")
        self.conf('[scan]\nxattrs = ["user.xdg.origin.url"]\n')
        self.ok("scan")
        e = self.ok("show", "a.txt", "--json")
        self.assertEqual(e["xattrs"], {"user.xdg.origin.url": "https://example.org/a"})
        self.conf("[scan]\nxattrs = []\n")
        self.ok("scan")
        e = self.ok("show", "a.txt", "--json")
        self.assertIsNone(e["xattrs"]); self.assertEqual(e["origin"], "")
        self.conf('[scan]\nxattrs = ["security.selinux"]\n')
        self.assertEqual(self.dl("scan").returncode, 2)

    def test_storage_modes(self):
        self.w("Documents/a.txt")
        db = self.db()
        os.makedirs(os.path.dirname(db)); os.chmod(os.path.dirname(db), 0o755)
        open(db, "w").close(); os.chmod(db, 0o644)
        self.ok("scan")
        self.assertEqual((mode(db), mode(os.path.dirname(db))), (0o600, 0o700))
        cache = self.h(".cache/doclog-search")
        os.makedirs(cache); os.chmod(cache, 0o755)
        subprocess.run([sys.executable, os.path.join(REPO, "search-provider", "doclog-search-reindex"), "-q"],
                       env=self.env, check=True)
        self.assertEqual((mode(cache), mode(cache + "/fts.db")), (0o700, 0o600))
        os.rename(db, db + ".real"); os.symlink(db + ".real", db)
        self.assertEqual(self.dl("stats").returncode, 2)


@unittest.skipUnless(shutil.which("git"), "git missing")
class Git(P):
    def test_no_wildcard_safe_directory(self):
        with open(DOCLOG) as f:
            self.assertNotIn("safe.directory=*", f.read())

    def test_credentials_stripped(self):
        self.repo()
        self.ok("scan")
        e = self.ok("show", "proj", "--json")
        self.assertEqual(e["git"]["remote"], "https://example.com/acme/proj.git")
        self.assertEqual((e["git"]["last_subject"], e["who"]), ("first commit", "Test Author"))
        with open(self.db(), "rb") as f:
            self.assertNotIn(b"hunter2", f.read())
        m = load(DOCLOG, "dl_p")
        for a, b in (("git@github.com:a/b.git", "git@github.com:a/b.git"), ("https://TOKEN@host/x", "https://host/x"),
                     ("ssh://git@host/x", "ssh://git@host/x"), ("ssh://me:pw@host/x", "ssh://host/x"),
                     ("/srv/repo.git", "/srv/repo.git"), ("ext::sh -c x", "")):
            self.assertEqual(m.strip_credentials(a), b)

    def test_worktree_and_packed(self):
        p = self.repo()
        git(p, "gc", "-q")
        git(p, "worktree", "add", "-q", "-b", "feat", self.h("Documents/wt"))
        self.ok("scan")
        e = self.ok("show", "wt", "--json")
        self.assertEqual((e["kind"], e["git"]["branch"], e["git"]["last_subject"]), ("worktree", "feat", "first commit"))

    def test_repo_config_runs_nothing(self):
        p = self.repo()
        flag = os.path.join(self.tmp, "pwned")
        hook = self.w("hook.sh", "#!/bin/sh\ntouch %s\n" % flag); os.chmod(hook, 0o755)
        for k, v in (("core.fsmonitor", hook), ("gpg.program", hook), ("log.showSignature", "true"), ("core.pager", hook)):
            git(p, "config", k, v)
        self.ok("scan")
        self.assertEqual(self.ok("show", "proj", "--json")["git"]["last_subject"], "first commit")
        self.ok("scan", "--baseline", "--no-zfs", "--db", os.path.join(self.tmp, "legacy.db"), "--root", self.h("Documents"))
        self.assertFalse(os.path.exists(flag))

    def test_foreign_and_hostile_repos(self):
        p = self.repo()
        m = load(DOCLOG, "dl_g")
        with mock.patch.object(m.os, "geteuid", return_value=os.geteuid() + 1):
            info = m.git_full_safe(p)
        self.assertEqual(set(info), {"vcs", "kind", "note"})
        self.w("Documents/fifo/.git/HEAD", "ref: refs/../../../x\n")
        os.mkfifo(self.h("Documents/fifo/.git/config"))
        self.w("Documents/fake/.git", "gitdir: %s\n" % self.tmp)
        r = subprocess.run([sys.executable, DOCLOG, "scan"], env=self.env, capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("branch", self.ok("show", "fifo", "--json")["git"])
        self.assertIn("note", self.ok("show", "fake", "--json")["git"])


class Forget(P):
    def test_forget_path(self):
        self.w("Documents/keep.txt"); self.ok("scan")
        self.w("Documents/Dir/zebrafile.txt"); self.w("Documents/Dir2/other.txt")
        self.ok("scan")
        self.ok("annotate", "Dir/zebrafile.txt", "--why", "hushhush")
        top = self.sql("SELECT MAX(id) FROM entries")[0][0]
        self.assertEqual(self.ok("forget", "Dir", "--dry-run", "--json")["forgotten"], 2)
        self.assertEqual(len(self.ok("search", "zebrafile", "--json")), 1)
        tool = os.path.join(REPO, "search-provider", "doclog-search-reindex")
        subprocess.run([sys.executable, tool, "-q"], env=self.env, check=True)
        self.ok("forget", "Dir")
        self.assertEqual(self.paths(), {"keep.txt", "Dir2", "Dir2/other.txt"})
        self.assertEqual(self.sql("SELECT rowid FROM entries_fts WHERE entries_fts MATCH 'zebrafile'"), [])
        self.assertNotIn("hushhush", json.dumps(self.ok("events", "--json")))
        self.assertNotIn("zebrafile", json.dumps(self.ok("events", "--json")))
        with open(self.db(), "rb") as f:
            self.assertNotIn(b"hushhush", f.read())
        c = sqlite3.connect(self.h(".cache/doclog-search/fts.db"))
        self.assertEqual(c.execute("SELECT rowid FROM hot WHERE hot MATCH 'zebrafile'").fetchall(), [])
        c.close()
        c = sqlite3.connect(self.db())
        with self.assertRaises(sqlite3.IntegrityError):
            c.execute("UPDATE events SET path='x'")
        c.close()
        self.ok("forget", "Dir2")
        self.w("Documents/new.txt"); self.ok("scan")
        self.assertGreater(self.ok("show", "new.txt", "--json")["id"], top)
        self.assertEqual(self.dl("forget", "missing").returncode, 2)
        self.assertEqual(self.dl("forget").returncode, 2)

    def test_excluded_later(self):
        self.w("Documents/a.iso"); self.w("Documents/b.iso"); self.w("Documents/c.txt")
        self.ok("scan")
        self.ok("annotate", "b.iso", "--why", "mine")
        self.conf('[scan]\nexclude = ["*.iso"]\n')
        self.assertEqual(self.ok("scan", "--dry-run", "--json")["stats"]["forgotten"], 1)
        self.assertEqual(len(self.paths()), 3)
        self.assertEqual(self.ok("scan", "--json")["stats"]["forgotten"], 1)
        self.assertEqual(self.paths(), {"b.iso", "c.txt"})
        self.assertEqual(self.ok("forget", "--excluded", "--json")["forgotten"], 1)
        self.assertEqual(self.paths(), {"c.txt"})


class Limits(P):
    def test_limits(self):
        for i in range(5):
            self.w("Documents/f%d" % i)
        self.assertEqual(self.dl("add", "f1", "--why", "x" * 20000).returncode, 2)
        self.assertEqual(self.dl("search", "x" * 2000).returncode, 2)
        self.assertEqual(self.dl("search", '"open').returncode, 2)
        self.assertEqual(self.dl("list", "--limit", "-1").returncode, 2)
        self.conf("[scan]\nmax_entries = 3\n")
        self.assertIn("max_entries", self.ok("scan", "--json")["stats"]["removal_check"])
        self.assertEqual(len(self.paths()), 3)
        self.conf("#" * 300000)
        self.assertEqual(self.dl("roots").returncode, 2)

    def test_off_switch(self):
        self.w("Documents/a")
        self.ok("scan")
        self.conf("enabled = false\n")
        self.assertEqual(self.dl("scan").returncode, 2)
        self.assertEqual(self.dl("scan", "--all").returncode, 2)
        self.assertEqual(self.paths(), {"a"})
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertFalse(load(os.path.join(REPO, "search-provider", "dlsearch.py"), "dls_p").enabled())


if __name__ == "__main__":
    unittest.main()
