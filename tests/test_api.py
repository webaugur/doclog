#!/usr/bin/env python3
"""Tests for the Search1 API, sources and the service on a private D-Bus."""
import json, os, shutil, subprocess, sys, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_generalize import Base, REPO

SP = os.path.join(REPO, "search-provider")
BUSCONF = """<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>"""

CLIENT = r'''
import json, os, subprocess, sys, time
from gi.repository import Gio, GLib
B, P, I = "com.webaugur.Doclog", "/com/webaugur/Doclog", "com.webaugur.Doclog.Search1"
c = Gio.bus_get_sync(Gio.BusType.SESSION)
def call(m, sig=None, args=(), i=I):
    return c.call_sync(B, P, i, m, GLib.Variant(sig, args) if sig else None, None, 0, 10000, None).unpack()
got = []
c.signal_subscribe(B, I, "Changed", P, None, 0, lambda *a: got.append(a[5].unpack()[0]))
p = subprocess.Popen([sys.executable, sys.argv[1]])
try:
    for _ in range(100):
        if c.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
                       GLib.Variant("(s)", (B,)), None, 0, 5000, None).unpack()[0]:
            break
        time.sleep(0.1)
    V = GLib.Variant
    r = call("Query", "(sa{sv})", ("thumper", {"limit": V("i", 5)}))[0]
    assert [x["source"] for x in r] == ["ammonite-link", "doclog", "doclog"], r
    assert call("Search", "(sa{sv})", ("thumper", {"offset": V("u", 1)}))[0][0]["id"] == r[1]["id"]
    assert call("GetItem", "(s)", (r[1]["id"],))[0]["path"] == r[1]["path"]
    assert len(call("Get", "(as)", ([r[0]["id"], "nope:1"],))[0]) == 1
    assert [s["name"] for s in call("ListSources")[0]] == ["doclog", "ammonite-link"]
    assert call("Activate", "(sa{sv})", (r[0]["id"], {}))[0] is True
    S = "org.gnome.Shell.SearchProvider2"
    ids = call("GetInitialResultSet", "(as)", (["10.0.0.3"],), S)[0]
    assert ids == [r[0]["id"]], ids
    assert call("GetResultMetas", "(as)", (ids,), S)[0][0]["name"] == "Thumper"
    f = sys.argv[2]
    with open(f + ".n", "w") as o:
        o.write("{}")
    os.replace(f + ".n", f)
    ctx = GLib.MainContext.default()
    end = time.time() + 10
    while not got and time.time() < end:
        ctx.iteration(False); time.sleep(0.05)
    assert ["ammonite-link"] in got, got
finally:
    p.kill(); p.wait()
'''


class Api(Base):
    def setUp(self):
        super().setUp()
        self.man = os.path.join(self.tmp, "sources.d")
        os.mkdir(self.man)
        self.env.update(DOCLOG_SOURCES_DIR=self.man, DOCLOG_TICK_MS="100")
        self.out = os.path.join(self.tmp, "out")
        self.cmd = self.w("fake-link", '#!/bin/sh\necho "$@" > "%s"\n' % self.out)
        os.chmod(self.cmd, 0o755)
        self.manifest("ammonite-link", 'name = "ammonite-link"\ndata = "$XDG_DATA_HOME/ammonite-link/search-hosts.json"\n'
                      'format = "ammonite-link-search"\nmax_version = 1\ntypes = ["host"]\n'
                      'activate = ["ammonite-link", "/usr/bin/ammonite-link", "%s"]\nplacement = "before-files"\n' % self.cmd)
        self.export()
        self.w("Documents/thumper.txt"); self.w("Music/thumper.ogg")
        self.ok("scan", "--all")

    def manifest(self, n, t):
        with open(os.path.join(self.man, n + ".toml"), "w") as f:
            f.write(t)

    def export(self, version=1, cmd=None):
        rec = {"id": "3f2a", "type": "host", "name": "Thumper", "description": "user@10.0.0.30", "extra": 1,
               "keywords": ["Thumper", "thumper.local", "10.0.0.30"], "icon": "network-server-symbolic",
               "activate": [cmd or self.cmd, "--host", "3f2a"]}
        self.data = self.w(".local/share/ammonite-link/search-hosts.json", json.dumps(
            {"format": "ammonite-link-search", "version": version, "source": "ammonite-link",
             "records": [rec, dict(rec, id="zz", type="other")]}))

    def q(self, *a):
        return self.ok("query", "--json", *a)

    def engine(self):
        p = mock.patch.dict(os.environ, self.env, clear=True)
        p.start(); self.addCleanup(p.stop)
        sys.path.insert(0, SP)
        for n in ("dlsearch", "dlapi"):
            sys.modules.pop(n, None)
        self.addCleanup(lambda: [sys.modules.pop(n, None) for n in ("dlsearch", "dlapi")])
        import dlapi
        return dlapi.Engine(budget_ms=5000)

    def test_query(self):
        r = self.q("thumper")
        self.assertEqual([x["source"] for x in r], ["ammonite-link", "doclog", "doclog"])
        self.assertEqual({x["path"] for x in r[1:]}, {self.h("Documents/thumper.txt"), self.h("Music/thumper.ogg")})
        self.assertEqual(len(self.q("thumper", "--limit", "1", "--offset", "2")), 1)
        self.assertEqual([x["path"] for x in self.q("thumper", "--under", self.h("Music"))], [self.h("Music/thumper.ogg")])
        self.assertEqual(len(self.q("10.0.0.3", "--type", "host")), 1)

    def test_bad_sources(self):
        self.manifest("broken", "not toml [")
        self.export(version=2)
        self.assertEqual({x["source"] for x in self.q("thumper")}, {"doclog"})
        self.export(cmd="/bin/sh")
        self.assertFalse(self.engine().activate("ammonite-link:3f2a"))

    def test_cache_invalidated(self):
        self.q("thumper")
        e = self.engine()
        self.assertEqual(e.query("quokka"), [])
        self.ok("add", self.w("Music/quokka.ogg"))
        subprocess.run([sys.executable, os.path.join(SP, "doclog-search-reindex"), "-q"], env=self.env, check=True)
        self.assertEqual(len(e.query("quokka")), 1)

    def test_legacy_guard(self):
        self.w(".local/share/dbus-1/services/org.local.DoclogSearchProvider.service")
        self.env["DOCLOG_PACKAGED"] = "1"
        self.assertEqual(self.q("thumper"), [])

    @unittest.skipUnless(shutil.which("dbus-run-session"), "no dbus-run-session")
    def test_dbus(self):
        self.q("thumper")
        conf = self.w("bus.conf", BUSCONF)
        r = subprocess.run(["dbus-run-session", "--config-file=" + conf, "--", sys.executable, "-c", CLIENT,
                            os.path.join(SP, "doclog-search-provider"), self.data],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        for _ in range(50):
            if os.path.exists(self.out):
                break
            time.sleep(0.1)
        self.assertTrue(os.path.exists(self.out))


if __name__ == "__main__":
    unittest.main()
