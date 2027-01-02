"""Firefoxを画面なしで動かし、WebDriver BiDi（ブラウザを外から動かす標準の方法）で操作する。標準ライブラリだけを使う。"""

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

from .edge import Edge

CANDIDATES = [Path(os.environ.get(v, "C:/none")) / "Mozilla Firefox/firefox.exe" for v in ("ProgramFiles", "ProgramFiles(x86)")]
CANDIDATES.append(Path("/Applications/Firefox.app/Contents/MacOS/firefox"))
FIREFOX = next((p for p in CANDIDATES if p.exists()), None) or (Path(p) if (p := shutil.which("firefox")) else None)
# 試験用の設定。普段のFirefoxの設定には触れない
PREFS = {
    "intl.accept_languages": "ja", "intl.locale.requested": "ja",
    # share.test は、共有の試験で使う架空の名前。このPCの中だけにつなぐ
    "network.dns.localDomains": "share.test",
    # ほかの場所への通信は、だれも待っていない番号へ回して止める
    "network.proxy.type": 1, "network.proxy.http": "127.0.0.1", "network.proxy.http_port": 9, "network.proxy.ssl": "127.0.0.1",
    "network.proxy.ssl_port": 9, "network.proxy.no_proxies_on": "127.0.0.1,share.test",
    "app.update.enabled": False, "app.normandy.enabled": False, "datareporting.policy.dataSubmissionEnabled": False,
    "toolkit.telemetry.enabled": False, "toolkit.telemetry.server": "", "browser.safebrowsing.malware.enabled": False,
    "browser.safebrowsing.phishing.enabled": False, "extensions.update.enabled": False, "network.captive-portal-service.enabled": False,
    "network.connectivity-service.enabled": False, "browser.shell.checkDefaultBrowser": False, "browser.aboutwelcome.enabled": False,
    "browser.startup.page": 0, "browser.newtabpage.enabled": False, "browser.sessionstore.resume_from_crash": False,
    "signon.rememberSignons": False, "trailhead.firstrun.didSeeAboutWelcome": True,
}
WATCH = """() => document.addEventListener('securitypolicyviolation',
  (e) => console.error('CSP ' + e.violatedDirective + ' ' + e.blockedURI))"""


class Firefox(Edge):
    def __init__(self, profile: Path):
        profile.mkdir(parents=True)
        (profile / "user.js").write_text("".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in PREFS.items()), encoding="utf-8")
        self.process = subprocess.Popen(
            [str(FIREFOX), "--headless", "--no-remote", "--wait-for-browser", "--remote-debugging-port", "0", "--profile", str(profile), "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "MOZ_CRASHREPORTER_DISABLE": "1"})

        def started():
            try:
                return json.loads((profile / "WebDriverBiDiServer.json").read_text(encoding="utf-8"))["ws_port"]
            except (OSError, ValueError, KeyError):  # まだないか、書いている途中
                return None

        try:
            self.begin(self.wait_for(started, "Firefoxの起動", 60))
        except Exception:  # 準備に失敗しても、Firefoxを残さない
            self.process.kill()
            self.process.wait()
            raise

    def begin(self, port: int) -> None:
        self.connect(port, "/session")
        # 試験用の証明書を、このブラウザの中だけで受け入れる。Windowsの設定は変えない
        made = self.call("session.new", capabilities={"alwaysMatch": {"acceptInsecureCerts": True}})
        self.version = made["capabilities"]["browserVersion"]
        self.context = self.wait_for(self.tab, "Firefoxのタブ")
        self.call("session.subscribe", events=["network.beforeRequestSent", "log.entryAdded"])
        self.call("script.addPreloadScript", functionDeclaration=WATCH)

    def tab(self):
        """使えるタブ。起動の途中では、まだないか、番号が決まっていない。"""
        for found in self.call("browsingContext.getTree")["contexts"]:
            if found.get("context") and found.get("url") == "about:blank":
                try:
                    self.call("browsingContext.navigate", context=found["context"], url="about:blank", wait="complete")
                except AssertionError:
                    return None
                return found["context"]
        return None

    def js(self, code: str):
        r = self.call("script.evaluate", expression=f"(async () => {{ {code} }})().then((v) => JSON.stringify(v))",
                      target={"context": self.context}, awaitPromise=True, userActivation=True)
        if r["type"] == "exception":
            raise AssertionError(r["exceptionDetails"]["text"])
        return json.loads(r["result"]["value"]) if r["result"]["type"] == "string" else None

    def go(self, url: str) -> None:
        self.call("browsingContext.navigate", context=self.context, url=url, wait="complete")

    def resize(self, width: int, height: int) -> None:
        self.call("browsingContext.setViewport", context=self.context, viewport={"width": width, "height": height})

    def press(self, *keys) -> None:
        """本物のキー入力。"""
        actions = [{"type": t, "value": k} for k in keys for t in ("keyDown", "keyUp")]
        self.call("input.performActions", context=self.context, actions=[{"type": "key", "id": "keys", "actions": actions}])

    def screenshot(self, path: Path) -> None:
        path.write_bytes(base64.b64decode(self.call("browsingContext.captureScreenshot", context=self.context, origin="document")["data"]))

    def requests(self) -> list:
        return [e["params"]["request"] for e in self.events if e.get("method") == "network.beforeRequestSent"]

    def problems(self) -> list:
        """スクリプトの例外、エラーの表示、CSPの違反。"""
        return [e["params"]["text"] for e in self.events if e.get("method") == "log.entryAdded" and e["params"]["level"] == "error"]

    def quit(self) -> None:
        self.call("browser.close")
