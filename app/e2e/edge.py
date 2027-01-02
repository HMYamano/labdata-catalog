"""Edgeを画面なしで動かし、DevTools（開発者用の制御機能）で操作する小さな部品。標準ライブラリだけを使う。"""

import base64
import json
import os
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path

CANDIDATES = [Path(os.environ.get(v, "C:/none")) / "Microsoft/Edge/Application/msedge.exe"
              for v in ("ProgramFiles(x86)", "ProgramFiles")]
CANDIDATES += [Path(f"/Applications/{n}.app/Contents/MacOS/{n}") for n in ("Microsoft Edge", "Google Chrome")]  # Mac（決定022）
EDGE = next((p for p in CANDIDATES if p.exists()), None)


class Edge:
    def __init__(self, profile: Path, *options):
        self.process = subprocess.Popen([
            str(EDGE), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-first-run",
            "--disable-background-networking", "--disable-sync", "--disable-component-update", "--disable-extensions",
            # share.test は、共有の試験で使う架空の名前。このPCの中だけにつなぐ
            "--host-resolver-rules=MAP share.test 127.0.0.1 , MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "--window-size=1200,900",
            "--lang=ja", "--accept-lang=ja",  # パソコンの言語が何でも、日本語の画面で試す
            *options, "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = profile / "DevToolsActivePort"

        def started():
            try:
                return port_file.read_text().split()
            except OSError:  # まだないか、Edgeが書いている途中
                return None

        port = int(self.wait_for(started, "Edgeの起動")[0])
        targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=10))
        path = next(t for t in targets if t["type"] == "page")["webSocketDebuggerUrl"].split(str(port), 1)[1]
        self.connect(port, path)
        for domain in ("Page", "Runtime", "Network", "Log"):
            self.call(f"{domain}.enable")

    def connect(self, port: int, path: str) -> None:
        """ブラウザとの間に、命令を送る通り道（WebSocket）を作る。"""
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=60)
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        self.stream = self.sock.makefile("rb")
        while self.stream.readline().strip():
            pass
        self.last_id = 0
        self.events = []

    @staticmethod
    def wait_for(condition, what: str, seconds: float = 30):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            value = condition()
            if value:
                return value
            time.sleep(0.05)
        raise AssertionError(f"時間切れ：{what}")

    def _send(self, text: str) -> None:
        data = text.encode()
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        key = (mask * (n // 4 + 1))[:n]
        self.sock.sendall(head + mask + (int.from_bytes(data) ^ int.from_bytes(key)).to_bytes(n))

    def _receive(self) -> dict:
        data = b""
        while True:
            first, n = self.stream.read(2)
            if n == 126:
                n = struct.unpack(">H", self.stream.read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self.stream.read(8))[0]
            part = self.stream.read(n)
            if first & 0x0F in (0, 1):
                data += part
                if first & 0x80:
                    return json.loads(data)

    def call(self, method: str, **params) -> dict:
        self.last_id += 1
        self._send(json.dumps({"id": self.last_id, "method": method, "params": params}))
        while True:
            message = self._receive()
            if message.get("id") == self.last_id:
                if "error" in message:
                    raise AssertionError(f"{method}: {message['error']} {message.get('message', '')}")
                return message["result"]
            self.events.append(message)

    def js(self, code: str):
        """ページの中で実行し、値を返す。await を使える。"""
        r = self.call("Runtime.evaluate", expression=f"(async () => {{ {code} }})()", awaitPromise=True,
                      returnByValue=True, userGesture=True)
        if "exceptionDetails" in r:
            raise AssertionError(r["exceptionDetails"].get("exception", {}).get("description", "JavaScriptの例外"))
        return r["result"].get("value")

    def js_soon(self, code: str):
        """画面の移動の途中で失敗しても、やり直す前提の実行。"""
        try:
            return self.js(code)
        except AssertionError:
            return None

    def wait(self, condition: str, seconds: float = 30):
        return self.wait_for(lambda: self.js_soon(f"return {condition}"), condition, seconds)

    def go(self, url: str) -> None:
        self.js("window.__old = true")
        self.call("Page.navigate", url=url)
        self.wait("!window.__old && document.readyState === 'complete'")

    def click(self, selector: str) -> None:
        self.js(f"document.querySelector({json.dumps(selector)}).click()")

    def submit(self, selector: str) -> None:
        """フォームを送り、次の画面が出るまで待つ。"""
        self.js(f"window.__old = true; document.querySelector({json.dumps(selector)}).click()")
        self.wait("!window.__old && document.readyState === 'complete'")

    def fill(self, selector: str, value: str) -> None:
        self.js(f"const e = document.querySelector({json.dumps(selector)}); e.value = {json.dumps(value)};"
                "for (const t of ['input', 'change']) e.dispatchEvent(new Event(t, {bubbles: true}));")

    def text(self, selector: str) -> str:
        return self.js(f"return document.querySelector({json.dumps(selector)}).innerText")

    def screenshot(self, path: Path) -> None:
        path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot", captureBeyondViewport=True)["data"]))

    def requests(self) -> list:
        return [e["params"]["request"] for e in self.events if e.get("method") == "Network.requestWillBeSent"]

    def problems(self) -> list:
        """スクリプトの例外と、CSPの違反。"""
        found = [e["params"]["exceptionDetails"]["text"] for e in self.events if e.get("method") == "Runtime.exceptionThrown"]
        return found + [e["params"]["entry"]["text"] for e in self.events
                        if e.get("method") == "Log.entryAdded" and e["params"]["entry"]["source"] in ("security", "violation")]

    def quit(self) -> None:
        self.call("Browser.close")

    def close(self) -> None:
        try:
            self.quit()
        except (AssertionError, OSError, ValueError):
            pass
        self.sock.close()
        try:
            self.process.wait(15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
