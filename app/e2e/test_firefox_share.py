"""Firefoxで、共有の検索と貸出の記録を使う試験（決定014、T05、T08、T13、T27）。

本物の共有用サーバー（HTTPS）を、127.0.0.1 と試験用の証明書で動かす。Windowsとふだんの Firefox の設定は変えない。
画面の写真を残す場合は、環境変数 LABDATA_SHOTS に、generated の中のフォルダを指定する。
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import unittest
from pathlib import Path

from . import testcert
from .edge import Edge
from .firefox import FIREFOX, Firefox
from .server import APP, GENERATED
from .test_edge_v1 import LAYOUT, PASSWORD

DOWN, ENTER = "\ue015", "\ue007"


@unittest.skipUnless(FIREFOX and testcert.OPENSSL, "Firefox か openssl がないため飛ばす")
class FirefoxShareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = GENERATED / f"_unittest-{os.getpid()}-firefox"
        cls.share = cls.dir / "data" / "share"
        cls.share.mkdir(parents=True)
        cls.addClassCleanup(lambda: Edge.wait_for(cls.removed, "一時フォルダの片付け", 15))
        cert, key = testcert.make(cls.dir / "cert")
        shutil.copy2(cert, cls.share / "cert.pem")
        shutil.copy2(key, cls.share / "key.pem")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        (cls.share / "config.json").write_text(json.dumps(
            {"host": testcert.HOST, "address": "127.0.0.1", "port": port, "allow": ["127.0.0.0/8"]}), encoding="utf-8")
        cls.url = f"https://{testcert.HOST}:{port}"
        env = {**os.environ, "LABDATA_DATA_DIR": str(cls.dir / "data"), "PYTHONUTF8": "1"}
        cls.run_python(env, str(APP / "manage.py"), "migrate", "-v0")
        cls.codes = json.loads(cls.run_python(env, str(APP / "e2e" / "sample_data.py"), PASSWORD))
        server = subprocess.Popen([sys.executable, "-B", str(APP / "share_server.py")], env={**env, "LABDATA_SHARE": "1"},
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(server.wait, 20)
        cls.addClassCleanup((cls.share / "stop").write_bytes, b"")
        Edge.wait_for(cls.running, "共有の開始")
        cls.fox = Firefox(cls.dir / "profile")
        cls.addClassCleanup(cls.fox.close)

    @classmethod
    def removed(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)
        return not cls.dir.exists()

    @classmethod
    def running(cls):
        try:
            return json.loads((cls.share / "status.json").read_text(encoding="utf-8"))["state"] == "running"
        except (OSError, ValueError):
            return False

    @staticmethod
    def run_python(env, *args) -> str:
        r = subprocess.run([sys.executable, "-B", *args], env=env, capture_output=True, text=True, encoding="utf-8")
        if r.returncode:
            raise AssertionError(r.stderr[-2000:])
        return r.stdout

    def setUp(self):
        f = self.fox
        f.call("storage.deleteCookies")
        f.go(self.url + "/")
        f.fill("[name=username]", "sato")
        f.fill("[name=password]", PASSWORD)
        f.submit("main button")

    def tearDown(self):
        outside = [r["url"] for r in self.fox.requests() if not r["url"].startswith((self.url + "/", "about:", "data:"))]
        self.assertEqual(outside, [])
        self.assertEqual(self.fox.problems(), [])

    def search(self, q):
        self.fox.fill("#q", q)
        self.fox.click("#search button")
        self.settled()

    def settled(self):
        self.fox.wait("!['', '検索しています。'].includes(document.getElementById('status').textContent)")

    def test_T05_T08_search_and_open_by_keyboard(self):
        f = self.fox
        self.assertEqual(f.js("return [location.pathname, location.protocol, isSecureContext]"), ["/", "https:", True])
        cookies = f.call("storage.getCookies")["cookies"]
        self.assertTrue(cookies and all(c["secure"] and c["httpOnly"] and c["sameSite"] == "strict" for c in cookies))
        self.assertEqual(f.js("return document.activeElement.id"), "q")
        f.press(*"run03", ENTER)
        self.settled()
        self.assertIn("ほかにバックアップ1件", f.text("#backup-note"))
        self.assertGreater(f.js("return globalThis.Highlight ? CSS.highlights.get('hit').size : 1"), 0)  # 一致した所の色
        rows = "return document.querySelectorAll('#results tbody tr').length"
        before = f.js(rows)
        f.click("#backup-toggle")
        f.wait("document.getElementById('backup-note').textContent.startsWith('うち')")
        self.assertEqual(f.js(rows), before + 1)
        f.js("document.getElementById('q').focus()")
        f.press(DOWN)
        code = f.js("return document.activeElement.querySelector('a.code').textContent")
        f.js("window.__old = true")
        f.press(ENTER)
        f.wait("!window.__old && document.readyState === 'complete'")
        self.assertEqual(f.text(".label").strip(), code)
        f.submit("#back a")  # 検索結果に戻る
        self.settled()
        self.assertEqual(f.js("return document.getElementById('q').value"), "run03")
        self.assertTrue(f.js("return !location.search && !location.hash.includes('run03')"))

    def test_T27_lend_and_return(self):
        f = self.fox
        f.go(f"{self.url}/hdds/{self.codes['normal']}")
        day = f.js("return document.querySelector('[name=due_on]').min")
        f.fill("[name=due_on]", day)
        f.submit("[name=action][value=lend]")
        self.assertIn("貸出中", f.text(".heading"))
        self.assertIn(day, f.text("#custody"))
        self.assertIn("佐藤 実験", f.text("#custody"))
        f.submit("[name=action][value=return]")
        self.assertIn("利用可", f.text(".heading"))

    def test_D020_walk_through_folders(self):
        f = self.fox
        f.go(f"{self.url}/browse?hdd={self.codes['normal']}")
        for name in ("2026-11", "JO15"):
            f.wait(f"[...document.querySelectorAll('button.folder')].some((b) => b.textContent === '{name}')")
            f.js(f"[...document.querySelectorAll('button.folder')].find((b) => b.textContent === '{name}').click()")
            f.wait(f"document.querySelector('#crumbs strong').textContent === '{name}'")
        f.wait("document.getElementById('status').textContent.includes('39件')")
        f.js("history.back()")
        f.wait("document.querySelector('#crumbs strong').textContent === '2026-11'")

    def test_T13_pages_fit_and_reading_is_refused(self):
        f = self.fox
        shots = os.environ.get("LABDATA_SHOTS")
        for width in (1200, 400):
            f.resize(width, 900)
            for path in ("/", "/hdds", f"/hdds/{self.codes['loaned']}", "/browse", "/password"):
                f.go(self.url + path)
                if path == "/":
                    self.search("run")
                found = f.js(LAYOUT)
                self.assertLessEqual(found["wide"], 0, (width, path))
                self.assertEqual(found["cut"], [], (width, path))
                if shots:
                    f.screenshot(Path(shots) / f"firefox-{width}-{path.strip('/').split('/')[0] or 'search'}.png")
        refused = f.js("const t = document.querySelector('meta[name=\"csrf-token\"]').content; const out = [];"
                       "for (const p of ['/api/local/start', '/api/scans', '/hdds/new']) out.push((await fetch(p, {method: 'POST',"
                       " headers: {'X-CSRFToken': t, 'Content-Type': 'application/json'}, body: '{}'})).status); return out")
        self.assertEqual(refused, [404, 403, 403])

    def test_D021_english_and_logout(self):
        f = self.fox
        f.submit(".language button")
        self.assertEqual(f.js("return document.documentElement.lang"), "en")
        f.submit(".language button")
        self.assertEqual(f.js("return document.documentElement.lang"), "ja")
        f.submit("form[action='/logout'] button")
        self.assertEqual(f.js("return [location.pathname, sessionStorage.length]"), ["/login", 0])


if __name__ == "__main__":
    unittest.main()
