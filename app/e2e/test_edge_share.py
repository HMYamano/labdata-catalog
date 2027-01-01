"""共有の通し試験（P10、T05、T13）。デスクトップアプリから共有を始め、別のブラウザから使う。

127.0.0.1 と、generated/ に作る試験用の証明書だけを使う。Windowsの設定は変えない。
"""

import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

from . import testcert
from .edge import EDGE, Edge
from .server import APP, GENERATED

PASSWORD = "tanuki-no-kasa-88"


@unittest.skipUnless(EDGE and testcert.OPENSSL, "Edge か openssl がないため飛ばす")
class ShareTest(unittest.TestCase):
    def setUp(self):
        self.dir = GENERATED / f"_unittest-{os.getpid()}-share"
        self.dir.mkdir(parents=True)
        self.addCleanup(lambda: Edge.wait_for(self.removed, "一時フォルダの片付け", 15))
        self.addCleanup(self.stop_share)
        self.cert, self.key = testcert.make(self.dir / "cert")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"https://{testcert.HOST}:{self.port}"

    def removed(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        return not self.dir.exists()

    def stop_share(self):
        """試験が途中で失敗しても、共有のプロセスを残さない。止まる前に片付けると、合図のファイルも消えてしまう。"""
        share = self.dir / "data" / "share"
        if (share / "running.lock").exists():
            (share / "stop").write_bytes(b"")
            Edge.wait_for(lambda: not (share / "stop").exists() or self.answers() is None, "共有の停止", 15)

    def start_app(self, profile):
        env = {**os.environ, "LABDATA_DATA_DIR": str(self.dir / "data"), "PYTHONUTF8": "1"}
        with open(self.dir / f"{profile}.txt", "w", encoding="utf-8") as log:
            p = subprocess.Popen([sys.executable, "-B", str(APP / "e2e" / "desktop_runner.py"), str(self.dir / "none")],
                                 env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait, 15)
        self.addCleanup(p.stdin.close)
        opening = p.stdout.readline().strip()
        self.assertIn("/open?", opening, (self.dir / f"{profile}.txt").read_text(encoding="utf-8")[-1500:])
        e = Edge(self.dir / profile)
        self.addCleanup(e.close)
        e.go(opening)
        return p, e, opening.split("/open?")[0]

    def choose(self, e, selector, path):
        root = e.call("DOM.getDocument")["root"]["nodeId"]
        node = e.call("DOM.querySelector", nodeId=root, selector=selector)["nodeId"]
        e.call("DOM.setFileInputFiles", files=[str(path)], nodeId=node)

    def answers(self):
        try:
            return int(testcert.get(self.port, self.cert).split()[1])
        except OSError:
            return None

    def test_T05_T13_others_can_search_over_https_but_never_read_or_register(self):
        app, e, desktop = self.start_app("app")
        # 最初の設定も、同じ窓の中で行う
        for name, value in (("username", "ope"), ("display_name", "担当者A"), ("password", PASSWORD), ("again", PASSWORD)):
            e.fill(f"[name={name}]", value)
        e.submit("main button")
        e.go(desktop + "/users")
        e.fill("form.fields [name=username]", "mem")
        e.fill("form.fields [name=display_name]", "担当者B")
        e.fill("form.fields [name=password]", PASSWORD)
        e.submit("form.fields button")
        temporary = e.text("#temporary")

        e.go(desktop + "/share")
        for name, value in (("host", testcert.HOST), ("address", "127.0.0.1"), ("port", str(self.port)), ("allow", "127.0.0.0/8"),
                            ("password", PASSWORD)):
            e.fill(f"#share-config [name={name}]", value)
        e.submit("#share-config button")
        self.choose(e, "#share-certificate [name=cert]", self.cert)
        self.choose(e, "#share-certificate [name=key]", self.key)
        e.fill("#share-certificate [name=password]", PASSWORD)
        e.submit("#share-certificate button")
        self.assertIsNone(self.answers())  # 始めるまでは、つながらない
        e.fill("#share-start [name=password]", PASSWORD)
        e.submit("#share-start button")
        self.assertEqual(e.text("#share-url"), self.url + "/")
        self.assertEqual(e.problems(), [])

        # ほかのパソコンの代わりに、設定を分けた別のブラウザから使う
        m = Edge(self.dir / "member", f"--ignore-certificate-errors-spki-list={testcert.fingerprint(self.cert)}")
        self.addCleanup(m.close)
        m.go(self.url + "/")
        m.fill("[name=username]", "mem")
        m.fill("[name=password]", temporary)
        m.submit("main button")
        m.fill("[name=old_password]", temporary)
        m.fill("[name=new_password1]", PASSWORD)
        m.fill("[name=new_password2]", PASSWORD)
        m.submit("main button")
        self.assertEqual(m.js("return [location.pathname, location.protocol, isSecureContext]"), ["/", "https:", True])
        cookies = m.call("Network.getCookies", urls=[self.url])["cookies"]
        self.assertTrue(cookies and all(c["secure"] and c["httpOnly"] for c in cookies))
        post = ("const t = document.querySelector('meta[name=\"csrf-token\"]').content; const out = {};"
                "for (const p of %s) out[p] = (await fetch(p, {method: 'POST', headers: {'X-CSRFToken': t,"
                " 'Content-Type': 'application/json'}, body: '{\"hdd\": \"LAB-2222-2222\", \"id_tail\": \"2222\", \"q\": \"a\"}'})).status;"
                "return out")
        refused = m.js(post % "['/api/local/start', '/api/local/status', '/api/local/list', '/api/scans', '/hdds/new', '/share', '/setup',"
                       " '/api/search']")
        self.assertEqual(refused, {"/api/local/start": 404, "/api/local/status": 404, "/api/local/list": 404, "/api/scans": 403,
                                   "/hdds/new": 403, "/share": 404, "/setup": 404, "/api/search": 200})
        outside = [r["url"] for r in m.requests() if not r["url"].startswith((self.url + "/", "about:"))]
        self.assertEqual(outside, [])
        # デスクトップアプリのサーバーは、窓の目印がない相手をすべて断る
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(desktop + "/login", timeout=5)
        refused.exception.close()
        self.assertEqual(refused.exception.code, 403)

        # 窓を閉じても、共有は続く
        app.stdin.close()
        app.wait(15)
        self.assertEqual(self.answers(), 200)
        m.go(self.url + "/hdds")
        self.assertEqual(m.js("return location.pathname"), "/hdds")

        # もう一度開いたアプリで、共有中と分かり、止められる
        _, again, desktop = self.start_app("app2")
        again.fill("[name=username]", "ope")
        again.fill("[name=password]", PASSWORD)
        again.submit("main button")
        again.go(desktop + "/share")
        self.assertIn("共有中", again.text("main"))
        again.submit("#share-stop")
        self.assertIn("共有していません", again.text("main"))
        self.assertIsNone(self.answers())


@unittest.skipUnless(testcert.OPENSSL, "openssl がないため飛ばす")
class ServerLimitTest(unittest.TestCase):
    """接続元の範囲の外、話を始めない相手、壊れた話。"""

    def serve(self, allow):
        import share_server

        folder = GENERATED / f"_unittest-{os.getpid()}-limit"
        self.addCleanup(shutil.rmtree, folder)
        self.cert, key = testcert.make(folder)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert, key)

        def application(environ, start_response):
            body = " ".join([environ["wsgi.url_scheme"], environ["REMOTE_ADDR"], environ.get("HTTP_X_A", "-")]).encode()
            start_response("200 OK", [("Content-Type", "text/plain"), ("Content-Length", str(len(body)))])
            return [body]

        config = {"host": testcert.HOST, "address": "127.0.0.1", "port": 0, "allow": [allow]}
        server = share_server.make_server(config, context, application)
        server.shutdown_timeout = 0.5
        server.prepare()
        threading.Thread(target=server.serve, daemon=True).start()
        self.addCleanup(server.stop)
        self.address = server.bind_addr
        return share_server

    def ask(self, **how):
        began = time.monotonic()
        answer = testcert.get(self.address[1], self.cert, **how)
        self.assertLess(time.monotonic() - began, 3)
        return answer

    def connect(self, source="127.0.0.1"):
        s = socket.create_connection(self.address, timeout=3, source_address=(source, 0))
        self.addCleanup(s.close)
        return s

    def is_cut(self, s, seconds):
        s.settimeout(seconds)
        try:
            return s.recv(1) == b""
        except TimeoutError:
            return False
        except OSError:
            return True

    def test_T13_outside_range_is_cut(self):
        self.serve("192.168.1.0/24")
        with self.assertRaises(OSError):
            self.ask()

    def test_T13_silent_clients_do_not_block_others_and_are_limited(self):
        limit = self.serve("127.0.0.0/8").MAX_PER_CLIENT
        if sys.platform == "darwin":
            self.skipTest("Macは、127.0.0.1のほかを試験の相手として使えない")
        silent = [self.connect("127.0.0.2") for _ in range(limit)]  # つないだまま、何も送らない
        self.assertRegex(self.ask(), rb"https 127\.0\.0\.1 -$")
        self.assertTrue(self.is_cut(self.connect("127.0.0.2"), 3))  # 1台が使える数を超えたら、切る
        for s in silent:
            s.close()
        # 切れた分は、また使える
        self.assertTrue(any(not self.is_cut(self.connect("127.0.0.2"), 0.2) for _ in range(20)))
        self.ask()

    def test_T13_broken_talk_does_not_stop_the_server(self):
        self.serve("127.0.0.0/8")
        for data in (b"GET / HTTP/1.1\r\n\r\n", b"\x16\x03\x01" + b"x" * 500, b""):
            s = self.connect()
            s.sendall(data)
            s.close()
        self.ask()

    def test_T13_long_or_forged_headers_are_refused(self):
        self.serve("127.0.0.0/8")
        self.assertRegex(self.ask(path="/" + "a" * 70_000), rb"^HTTP/1\.1 4\d\d ")
        # 「_」を使って、別の見出しになりすませない
        self.assertRegex(self.ask(path="/ HTTP/1.1\r\nX_A: forged\r\nX-B:"), rb"127\.0\.0\.1 -$")


if __name__ == "__main__":
    unittest.main()
