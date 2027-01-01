"""v1.0の画面を、実際のEdgeで動かす試験（T06、T08、T10、T26、T27）と、全画面の見た目の点検。

画面の写真を残す場合は、環境変数 LABDATA_SHOTS に、generated の中のフォルダを指定する。
"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from .edge import EDGE, Edge
from .server import APP, GENERATED, Server

PASSWORD = "tanuki-no-kasa-88"
# 画面の外へはみ出す部品と、重なって読めない部品を探す
LAYOUT = """
  const wide = document.documentElement.scrollWidth - document.documentElement.clientWidth;
  const cut = [...document.querySelectorAll('main button, main .button, main .badge, main h1, main dd, main label')].filter((e) =>
    e.checkVisibility() && e.scrollWidth > e.clientWidth + 2 && e.clientWidth > 0 && getComputedStyle(e).display !== 'inline'
    ).map((e) => e.tagName + ':' + e.textContent.trim().slice(0, 20));
  return { wide, cut };
"""


@unittest.skipUnless(EDGE, "Edge がないため飛ばす")
class V1Base(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.server = Server(cls.__name__)
        cls.addClassCleanup(cls.server.close)
        r = subprocess.run([sys.executable, "-B", str(APP / "e2e" / "sample_data.py"), PASSWORD], env=cls.server.env,
                           capture_output=True, text=True, encoding="utf-8")
        if r.returncode:
            raise AssertionError(r.stderr[-2000:])
        cls.codes = json.loads(r.stdout)
        cls.edge = Edge(cls.server.dir / "profile")
        cls.addClassCleanup(cls.edge.close)
        cls.login("ope")

    @classmethod
    def login(cls, name):
        e = cls.edge
        e.call("Network.clearBrowserCookies")
        e.go(cls.server.url + "/login")
        e.fill("[name=username]", name)
        e.fill("[name=password]", PASSWORD)
        e.submit("main button")

    def go(self, path):
        self.edge.go("about:blank")  # 同じ画面の # だけの移動にしない
        self.edge.go(self.server.url + path)

    def search(self, q):
        e = self.edge
        e.fill("#q", q)
        e.click("#search button")
        self.settled()

    def settled(self):
        self.edge.wait("!['', '検索しています。'].includes(document.getElementById('status').textContent)")

    def tearDown(self):
        outside = [r["url"] for r in self.edge.requests()
                   if not r["url"].startswith((self.server.url + "/", "about:", "data:"))]
        self.assertEqual(outside, [])
        self.assertEqual(self.edge.problems(), [])
        self.assertNotIn("run03", self.server.log_text())


class ActionTest(V1Base):
    def press(self, key):
        code = {"Enter": 13, "ArrowDown": 40, "ArrowUp": 38, "/": 191}[key]
        text = {"Enter": "\r", "/": "/"}.get(key)
        self.edge.call("Input.dispatchKeyEvent", type="keyDown", key=key, windowsVirtualKeyCode=code, **({"text": text} if text else {}))
        self.edge.call("Input.dispatchKeyEvent", type="keyUp", key=key, windowsVirtualKeyCode=code)

    def test_T08_backup_copies_are_counted_apart_and_shown_on_request(self):
        e = self.edge
        self.go("/")
        self.search("run03")
        self.assertIn("ほかにバックアップ1件", e.text("#backup-note"))
        rows = "return document.querySelectorAll('#results tbody tr').length"
        before = e.js(rows)
        e.click("#backup-toggle")
        e.wait("document.getElementById('backup-note').textContent.startsWith('うち')")
        self.assertEqual(e.js(rows), before + 1)

    def test_P7_keyboard_only_search_open_and_return(self):
        e = self.edge
        self.go("/")
        self.assertEqual(e.js("return document.activeElement.id"), "q")
        e.call("Input.insertText", text="run03")
        self.press("Enter")
        self.settled()
        self.press("ArrowDown")
        self.assertEqual(e.js("return document.activeElement.tagName"), "TR")
        code = e.js("return document.activeElement.querySelector('a.code').textContent")
        e.js("window.__old = true")
        self.press("Enter")
        e.wait("!window.__old && document.readyState === 'complete'")
        self.assertEqual(e.text(".label").strip(), code)
        e.submit("#back a")  # 検索結果に戻る
        self.settled()
        self.assertEqual(e.js("return document.getElementById('q').value"), "run03")
        self.assertTrue(e.js("return !location.search && !location.hash.includes('run03')"))
        self.assertGreater(e.js("return CSS.highlights.get('hit').size"), 0)

    def test_T27_lend_and_return_on_the_page(self):
        e = self.edge
        self.go(f"/hdds/{self.codes['normal']}")
        e.submit("[name=action][value=lend]")
        self.assertIn("貸出中", e.text(".heading"))
        e.submit("[name=action][value=return]")
        self.assertIn("利用可", e.text(".heading"))

    def test_T26_previous_list_is_restored_on_the_page(self):
        e = self.edge
        self.go(f"/hdds/{self.codes['normal']}")
        count = "return document.querySelector('td[data-label=\"件数\"]').textContent"
        before = e.js(count)
        e.click(".restore summary")
        e.submit(".restore button")
        self.assertNotEqual(e.js(count), before)
        e.submit(".restore button")
        self.assertEqual(e.js(count), before)


class LookBase(V1Base):
    def look(self, look, width, scheme):
        e = self.edge
        folder = os.environ.get("LABDATA_SHOTS")
        c = self.codes
        pages = {"search": "/", "hdds": "/hdds", "hdd": f"/hdds/{c['normal']}", "hdd-loaned": f"/hdds/{c['loaned']}",
                 "hdd-missing": f"/hdds/{c['missing']}", "hdd-new": "/hdds/new", "hdd-edit": f"/hdds/{c['normal']}/edit",
                 "scan": f"/hdds/{c['normal']}/scan", "users": "/users", "handover": f"/users/{c['leaver']}/handover",
                 "history": "/history", "password": "/password", "backup": "/backup", "export": "/export", "login": "/login", "missing-page": "/nothing"}
        self.addCleanup(e.call, "Emulation.clearDeviceMetricsOverride")
        self.addCleanup(e.call, "Emulation.setEmulatedMedia", features=[])
        bad = {}
        e.call("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
        e.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": scheme}])
        for name, path in pages.items():
            self.go(path)
            if name == "search":
                self.search("run/fig1" if width < 1000 else "run0")
            found = e.js(LAYOUT)
            if found["wide"] > 0 or found["cut"]:
                bad[name] = found
            if folder:
                Path(folder).mkdir(parents=True, exist_ok=True)
                e.screenshot(Path(folder) / f"{look}-{name}.png")
        self.assertEqual(bad, {})


@unittest.skipUnless(EDGE, "Edge がないため飛ばす")
class DesktopLookTest(unittest.TestCase):
    """管理用パソコンのアプリだけで開ける画面。"""

    def test_T13_pages_of_the_app_fit(self):
        folder = GENERATED / f"_unittest-{os.getpid()}-look"
        folder.mkdir(parents=True)
        self.addCleanup(lambda: Edge.wait_for(lambda: shutil.rmtree(folder, ignore_errors=True) or not folder.exists(), "片付け", 15))
        env = {**os.environ, "LABDATA_DATA_DIR": str(folder / "data"), "PYTHONUTF8": "1"}
        p = subprocess.Popen([sys.executable, "-B", str(APP / "e2e" / "desktop_runner.py"), str(folder)], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait, 15)
        self.addCleanup(p.stdin.close)
        opening = p.stdout.readline().strip()
        url = opening.split("/open?")[0]
        e = Edge(folder / "profile")
        e.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
        self.addCleanup(e.close)
        bad = {}

        def look(name):
            for shape, width in (("light", 1200), ("narrow", 390)):
                e.call("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
                found = e.js(LAYOUT)
                if found["wide"] > 0 or found["cut"]:
                    bad[f"{shape}-{name}"] = found
                if os.environ.get("LABDATA_SHOTS"):
                    Path(os.environ["LABDATA_SHOTS"]).mkdir(parents=True, exist_ok=True)
                    e.screenshot(Path(os.environ["LABDATA_SHOTS"]) / f"{shape}-app-{name}.png")

        e.go(opening)
        self.assertEqual(e.js("return location.pathname"), "/setup")
        look("setup")
        e.submit("a[href='/restore']")  # 新しいパソコンでは、ログインの前に復元を選べる
        look("restore")
        e.go(url + "/setup")
        for name, value in (("username", "ope"), ("display_name", "運用 花子"), ("password", PASSWORD), ("again", PASSWORD)):
            e.fill(f"[name={name}]", value)
        e.submit("main button")
        for name in ("share", "backup"):
            e.go(f"{url}/{name}")
            look(name)
        e.go(url + "/hdds/new")
        e.fill("[name=name]", "窓の確認")
        e.submit("main button")
        e.submit("main a[href$='/scan']")
        look("scan")
        self.assertEqual(bad, {})
        self.assertEqual(e.problems(), [])


class LightTest(LookBase):
    def test_T13_every_page_fits(self):
        self.look("light", 1200, "light")


class DarkTest(LookBase):
    def test_T13_every_page_fits_in_dark(self):
        self.look("dark", 1200, "dark")


class NarrowTest(LookBase):
    def test_T13_every_page_fits_in_a_narrow_window(self):
        self.look("narrow", 390, "light")


if __name__ == "__main__":
    unittest.main()
