"""実際のEdgeと実際のサーバーで、画面を通して動かす試験（T01〜T05、T13、T25）。

フォルダ選択の窓だけは自動で操作できないため、選んだ結果を差し替える。
- opfs：ブラウザの中の本物のフォルダ（OPFS）。取っ手の種類は、フォルダ選択の結果と同じ
- fake：読み取りの失敗や取り外しを再現する、作り物の取っ手

実行（リポジトリの最上位で）: uv run --locked python -B -m unittest discover -s app -p "test_edge.py" -t app
画面の写真を残す場合は、環境変数 LABDATA_SHOTS に、generated の中のフォルダを指定する。
"""

import json
import os
import shutil
import sys
import unicodedata
import unittest
from pathlib import Path

from .edge import EDGE, Edge
from .server import APP, Server

sys.path.insert(0, str(APP.parent / "scanner"))
import labdata_scan  # noqa: E402

PASSWORD = "tanuki-no-kasa-88"
NFD = unicodedata.normalize("NFD", "ガラス基板")
XSS = "<img src=x onerror=window.__xss=1>.txt"
FILES = {"JO15/run03.TIF": 3, "ＪＯ１５/ＲＵＮ０４.tif": 4, "ﾃﾞｰﾀ/結果　１.csv": 5, f"{NFD}/ばね.txt": 6, "Thumbs.db": 1}

# window.__tree: {相対パス: サイズ、または {error: 名前}}。フォルダの失敗は "フォルダ/" と書く
FAKE = """
window.__pick = 'fake';
window.__gone = false;
function fakeDir(prefix) {
  return { kind: 'directory', name: 'ひみつの起点フォルダ', async *entries() {
    const gone = () => { if (window.__gone) throw new DOMException('x', 'NotFoundError'); };
    gone();
    const own = window.__tree[prefix];
    if (own && own.error) throw new DOMException('x', own.error);
    const names = new Map();
    for (const p of Object.keys(window.__tree)) {
      if (!p.startsWith(prefix) || p === prefix) continue;
      const rest = p.slice(prefix.length);
      const i = rest.indexOf('/');
      if (i < 0) names.set(rest, 'file'); else names.set(rest.slice(0, i), 'directory');
    }
    let n = 0;
    for (const [name, kind] of names) {
      n += 1;
      if (window.__goneAfter && n > window.__goneAfter) window.__gone = true;
      gone();
      if (kind === 'directory') { yield [name, fakeDir(prefix + name + '/')]; continue; }
      const v = window.__tree[prefix + name];
      yield [name, { kind, name, async getFile() {
        gone();
        if (v.error) throw new DOMException('x', v.error);
        return { size: v, lastModified: 1700000000000.5 };
      } }];
    }
  } };
}
window.showDirectoryPicker = async () => {
  if (window.__pick !== 'opfs') return fakeDir('');
  return (await navigator.storage.getDirectory()).getDirectoryHandle('disk');
};
"""


@unittest.skipUnless(EDGE, "Edge がないため飛ばす")
class EdgeTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.server = Server("edge")
        cls.addClassCleanup(cls.server.close)
        cls.edge = Edge(cls.server.dir / "profile")
        cls.addClassCleanup(cls.edge.close)
        cls.edge.call("Page.addScriptToEvaluateOnNewDocument", source=FAKE)
        # 仮パスワードでのログインと、最初の変更（P2）
        e = cls.edge
        e.go(cls.server.url + "/")
        e.fill("[name=username]", "ope")
        e.fill("[name=password]", cls.server.temporary_password)
        e.submit("main button")
        assert e.js("return location.pathname") == "/password"
        e.fill("[name=old_password]", cls.server.temporary_password)
        e.fill("[name=new_password1]", PASSWORD)
        e.fill("[name=new_password2]", PASSWORD)
        e.submit("main button")
        assert e.js("return location.pathname") == "/"

    def shot(self, name):
        folder = os.environ.get("LABDATA_SHOTS")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
            self.edge.screenshot(Path(folder) / f"{name}.png")

    def new_hdd(self, name):
        e = self.edge
        e.go(self.server.url + "/hdds/new")
        e.fill("[name=name]", name)
        e.fill("[name=location]", "実験室 棚2")
        e.submit("main button")
        return e.text(".label").strip()

    def read(self, code, tree=None, scope="", tail=None, wait="confirm"):
        """フォルダを選び、読み取りが終わるまで進める。"""
        e = self.edge
        e.go(f"{self.server.url}/hdds/{code}/scan{scope and '?scope=' + scope}")
        if tree is not None:
            e.js(f"window.__tree = {json.dumps(tree)}")
        e.fill("#tail", tail or code[-4:].lower())
        e.click("#browse")
        if wait:
            e.wait(f"!document.getElementById('step-{wait}').hidden")

    def register(self, code, tree):
        self.read(code, tree)
        self.edge.click("#send")
        self.edge.wait("!document.getElementById('step-done').hidden")

    def test_T03_screen_explains_what_to_do_while_the_folder_window_is_open(self):
        e = self.edge
        code = self.new_hdd("窓の説明")
        e.go(f"{self.server.url}/hdds/{code}/scan")
        e.js("window.showDirectoryPicker = () => new Promise((_, no) => {"
             " window.__close = () => no(new DOMException('x', 'AbortError')); })")
        e.fill("#tail", code[-4:])
        e.click("#browse")
        e.wait("document.getElementById('status').textContent.includes('フォルダーの選択')", 5)
        e.js("window.__close()")
        e.wait("document.getElementById('status').textContent.includes('許可されませんでした')", 5)

    def scope_of(self, code):
        self.edge.go(f"{self.server.url}/hdds/{code}")
        return self.edge.js("return new URL(document.querySelector('main td a').href).searchParams.get('scope')")

    def search(self, q, hdd=""):
        e = self.edge
        e.go(self.server.url + "/")
        e.fill("#q", q)
        e.fill("#hdd", hdd)
        e.click("#search button")
        e.wait("!['', '検索しています。'].includes(document.getElementById('status').textContent)")
        return e.js("return [...document.querySelectorAll('#results .path')].map(x => x.firstChild.textContent)"
                    ".filter(t => !t.startsWith('範囲：'))")

    def sent(self):
        return [(r["url"], r.get("postData", "")) for r in self.edge.requests()]

    def test_T02_T03_register_real_folder_and_search(self):
        e = self.edge
        code = self.new_hdd("通しの確認")
        self.shot("hdd-new")
        e.js("const root = await navigator.storage.getDirectory(); const disk = await root.getDirectoryHandle('disk', {create: true});"
             f"for (const [p, n] of Object.entries({json.dumps(FILES)})) {{ const parts = p.split('/'); const name = parts.pop();"
             " let d = disk; for (const x of parts) d = await d.getDirectoryHandle(x, {create: true});"
             " const w = await (await d.getFileHandle(name, {create: true})).createWritable();"
             " await w.write('極秘の中身'.repeat(n)); await w.close(); }")
        e.events.clear()

        # T03：送信前に中止すると、一覧は送られない
        self.read(code, wait="")
        e.wait("window.__pick")
        e.go(f"{self.server.url}/hdds/{code}/scan")
        e.js("window.__pick = 'opfs'")
        e.fill("#tail", code[-4:])
        e.click("#browse")
        e.wait("!document.getElementById('step-confirm').hidden")
        self.assertIn("4件", e.text("#summary"))
        self.shot("scan-confirm")
        e.click("#discard")
        e.wait("!document.getElementById('step-select').hidden")
        bodies = json.dumps(self.sent(), ensure_ascii=False)
        for word in ("run03", "JO15", "disk", "chunks"):
            self.assertNotIn(word, bodies)

        # 中止した後に、登録し直せる
        e.fill("#tail", code[-4:])
        e.click("#browse")
        e.wait("!document.getElementById('step-confirm').hidden")
        e.click("#send")
        e.wait("!document.getElementById('step-done').hidden")
        self.assertIn("4件", e.text("#done"))
        chunk = [json.loads(b) for u, b in self.sent() if u.endswith("/chunks")]
        self.assertEqual({f[0] for c in chunk for f in c["files"]}, set(FILES) - {"Thumbs.db"})
        bodies = json.dumps(self.sent(), ensure_ascii=False)
        for word in ("極秘", "disk", "C:"):  # 中身、選んだフォルダの名前、絶対パスは送らない
            self.assertNotIn(word, bodies)

        # T02：表記が違っても見つかり、元の表記のまま表示する
        self.assertEqual(self.search("jo15", code), ["JO15/run03.TIF", "ＪＯ１５/ＲＵＮ０４.tif"])
        self.shot("search")
        self.assertEqual(self.search("ガラス", code), [f"{NFD}/ばね.txt"])
        self.assertEqual(self.search("データ 1", code), ["ﾃﾞｰﾀ/結果　１.csv"])
        self.assertEqual(self.search("な", code), [])
        self.assertEqual(e.text("#status"), "登録範囲に一致なし")

    def choose_list(self, code, path, scope=""):
        """スキャナーが作った一覧ファイルを選ぶ。"""
        e = self.edge
        e.go(f"{self.server.url}/hdds/{code}/scan{scope and '?scope=' + scope}")
        e.fill("#tail", code[-4:])
        root = e.call("DOM.getDocument")["root"]["nodeId"]
        node = e.call("DOM.querySelector", nodeId=root, selector="#list-file")["nodeId"]
        e.call("DOM.setFileInputFiles", files=[str(path)], nodeId=node)
        e.click("#load")

    def test_T03_list_file_from_scanner_registers_long_paths(self):
        e = self.edge
        src = self.server.dir / "ひみつの起点"
        deep = "/".join(["とても長いフォルダの名前" * 4] * 9) + "/深いところ.tif"
        for rel in (deep, "JO15/run03.TIF"):
            p = "\\\\?\\" + str(src) + "\\" + rel.replace("/", "\\")
            os.makedirs(os.path.dirname(p))
            with open(p, "wb") as f:
                f.write("極秘の中身".encode())
        self.addCleanup(shutil.rmtree, "\\\\?\\" + str(src))
        path = labdata_scan.save(labdata_scan.scan(src), src, self.server.dir / "lists")
        code = self.new_hdd("スキャナーの確認")
        e.events.clear()
        self.choose_list(code, path)
        e.wait("!document.getElementById('step-confirm').hidden")
        self.assertIn("2件", e.text("#summary"))
        self.assertIn("HDDを読んだ日時", e.text("#summary"))
        self.shot("list-confirm")
        bodies = json.dumps(self.sent(), ensure_ascii=False)
        for word in ("run03", "深いところ", "ひみつの起点"):
            self.assertNotIn(word, bodies)
        e.click("#send")
        e.wait("!document.getElementById('step-done').hidden")
        bodies = json.dumps(self.sent(), ensure_ascii=False)
        for word in ("極秘", "ひみつの起点", "C:"):
            self.assertNotIn(word, bodies)
        self.assertEqual(self.search("深いところ", code), [deep])

        # 途中で切れたファイルと、関係のないファイルは受け付けない
        text = path.read_text(encoding="utf-8")
        cut, other = path.with_name("cut.jsonl"), path.with_name("other.txt")
        cut.write_text("\n".join(text.splitlines()[:-1]), encoding="utf-8")
        other.write_text("関係のない文", encoding="utf-8")
        for bad, message in ((cut, "最後まで"), (other, "スキャナーで作った一覧ではありません")):
            self.choose_list(code, bad, self.scope_of(code))
            e.wait("!document.getElementById('error').hidden")
            self.assertIn(message, e.text("#error"))

    def test_T03_scanner_is_first_and_browser_reading_remains(self):
        code = self.new_hdd("順番の確認")
        e = self.edge
        e.go(f"{self.server.url}/hdds/{code}/scan")
        self.assertTrue(e.js("return document.getElementById('load').checkVisibility()"))
        self.assertFalse(e.js("return document.getElementById('browse').checkVisibility()"))
        e.click("#direct summary")
        self.assertTrue(e.js("return document.getElementById('browse').checkVisibility()"))

    def test_T04_connection_loss_while_sending_is_recovered(self):
        e = self.edge
        code = self.new_hdd("通信断の確認")
        self.read(code, {f"net/{i}.txt": i for i in range(5)})
        offline = {"latency": 0, "downloadThroughput": -1, "uploadThroughput": -1}
        e.call("Network.emulateNetworkConditions", offline=True, **offline)
        e.click("#send")
        e.wait("document.getElementById('status').textContent.includes('もう一度送ります')")
        e.call("Network.emulateNetworkConditions", offline=False, **offline)
        e.wait("!document.getElementById('step-done').hidden")
        self.assertEqual(len(self.search("net/", code)), 5)

    def test_T25_other_folder_is_stopped(self):
        e = self.edge
        code = self.new_hdd("取り違えの確認")
        self.register(code, {f"正しい/{i:02d}.txt": i for i in range(30)})
        scope = self.scope_of(code)
        e.go(f"{self.server.url}/hdds/{code}/scan?scope={scope}")
        e.fill("#tail", "0000")
        e.click("#browse")
        self.assertIn("合いません", e.text("#error"))

        self.read(code, {f"違う/{i:02d}.txt": i for i in range(30)}, scope)
        e.click("#send")
        e.wait("!document.getElementById('step-compare').hidden")
        self.assertIn("別のHDDまたは別のフォルダの可能性", e.text("#low"))
        self.assertTrue(e.js("return document.getElementById('apply').disabled"))
        self.shot("rescan-low")
        e.click("#cancel")
        e.wait("!document.getElementById('step-select').hidden")
        self.assertEqual(len(self.search("正しい", code)), 30)
        self.assertEqual(self.search("違う", code), [])

        self.read(code, {**{f"正しい/{i:02d}.txt": i for i in range(1, 30)}, "正しい/新.txt": 1}, scope)
        e.click("#send")
        e.wait("!document.getElementById('step-compare').hidden")
        self.shot("rescan-ok")
        e.click("#apply")
        e.wait("!document.getElementById('step-done').hidden")
        self.assertEqual(len(self.search("正しい", code)), 30)
        self.assertEqual(self.search("正しい/00", code), [])

    def test_P6_unreadable_places_need_confirmation(self):
        e = self.edge
        code = self.new_hdd("読めない場所の確認")
        self.read(code, {"a/1.txt": 1, "長い/": {"error": "NotFoundError"}, "b.txt": {"error": "NotAllowedError"}, "c.txt": 1})
        listed = e.text("#unreadable-list")
        self.assertIn("長い：見つかりません。パスが長すぎるか", listed)
        self.assertIn("b.txt：権限がない可能性", listed)
        self.assertTrue(e.js("return document.getElementById('send').disabled"))
        self.shot("scan-unreadable")
        e.click("#unreadable-ok")
        e.click("#send")
        e.wait("!document.getElementById('step-done').hidden")
        self.assertEqual(self.search("txt", code), ["a/1.txt", "c.txt"])
        e.go(f"{self.server.url}/hdds/{code}")
        self.assertIn("2か所", e.text("main"))

    def test_P6_disconnection_is_a_failure_and_sends_nothing(self):
        e = self.edge
        code = self.new_hdd("取り外しの確認")
        e.go(f"{self.server.url}/hdds/{code}/scan")
        e.js(f"window.__tree = {json.dumps({f'gone{i}.txt': i for i in range(50)})}; window.__goneAfter = 20")
        e.events.clear()
        e.fill("#tail", code[-4:])
        e.click("#browse")
        e.wait("!document.getElementById('error').hidden")
        self.assertIn("HDDの接続を確かめて", e.text("#error"))
        self.assertNotIn("gone", json.dumps(self.sent()))

    def test_P6_stop_button(self):
        e = self.edge
        code = self.new_hdd("中止の確認")
        e.go(f"{self.server.url}/hdds/{code}/scan")
        e.js("window.showDirectoryPicker = async () => ({kind: 'directory', name: 'x', async *entries() {"
             " for (let i = 0; ; i += 1) { await new Promise((ok) => setTimeout(ok, 5));"
             " yield ['f' + i, {kind: 'file', getFile: async () => ({size: 1, lastModified: 0})}]; } }})")
        e.fill("#tail", code[-4:])
        e.click("#browse")
        e.wait("document.getElementById('progress').textContent")
        e.click("#stop")
        e.wait("document.getElementById('status').textContent.includes('送っていません')")

    def test_P6_core_excludes_os_files_and_limits_depth_and_splits(self):
        r = self.edge.js("""
          const core = await import('/static/catalog/scan-core.js');
          const loop = {kind: 'directory', async *entries() { yield ['d', loop]; }};
          const a = await core.scanFolder(loop);
          const chunks = core.makeChunks(Array.from({length: 4500}, (_, i) => ['f' + i, 1, 1]));
          const long = core.makeChunks([['x'.repeat(900000), 1, 1], ['y'.repeat(900000), 1, 1]]);
          return {errors: a.unreadable.map((u) => u.error), folders: a.folders, sizes: chunks.map((c) => c.length),
            long: long.length, none: core.makeChunks([]).length,
            excluded: ['$RECYCLE.BIN', 'System Volume Information', '.DS_Store', 'THUMBS.DB', 'data.db'].map(core.isExcluded)};
        """)
        self.assertEqual(r, {"errors": ["DepthLimit"], "folders": 64, "sizes": [2000, 2000, 500], "long": 2, "none": 0,
                             "excluded": [True, True, True, True, False]})

    def test_P7_names_are_never_interpreted_as_html(self):
        code = self.new_hdd("<b>太字</b>")
        self.register(code, {XSS: 1})
        self.assertEqual(self.search("onerror", code), [XSS])
        self.assertIsNone(self.edge.js("return window.__xss ?? null"))

    def test_T01_same_name_hdds_are_distinguished(self):
        codes = {self.new_hdd("同名のHDD") for _ in range(2)}
        for c in codes:
            self.register(c, {"same/file.txt": 1})
        self.assertEqual(len(self.search("same/file")), 2)
        shown = self.edge.js("return [...document.querySelectorAll('#results a.code')].map(a => a.textContent)")
        self.assertEqual(set(shown), codes)
        self.assertEqual(len(self.search("same/file", min(codes))), 1)

    def test_T05_stopped_or_logged_out_user_sees_nothing(self):
        e = self.edge
        e.go(self.server.url + "/")
        cookie = e.call("Network.getCookies", urls=[self.server.url])["cookies"]
        session = next(c for c in cookie if c["name"] == "sessionid")
        self.assertTrue(session["httpOnly"])
        e.call("Network.deleteCookies", name="sessionid", url=self.server.url)
        try:
            e.fill("#q", "txt")
            e.click("#search button")
            e.wait("document.getElementById('status').textContent.includes('ログインの期限が切れました')")
            self.assertEqual(e.js("return document.querySelectorAll('#results tbody tr').length"), 0)
        finally:
            e.call("Network.setCookie", name="sessionid", value=session["value"], url=self.server.url, httpOnly=True,
                   sameSite="Strict")

    def tearDown(self):
        # T13：どの操作でも、このサーバー以外と通信しない。スクリプトの例外とCSPの違反もない
        outside = [u for u, _ in self.sent() if not u.startswith(self.server.url + "/")
                   and u != "about:blank" and not u.startswith("data:")]  # data: は、日付の欄などEdge自身が持つ絵。通信ではない
        self.assertEqual(outside, [])
        self.assertEqual(self.edge.problems(), [])
        # ログに、ファイル名、パス、検索語が残らない
        log = self.server.log_text()
        for word in ("JO15", "txt", "gone", "正しい", "onerror"):
            self.assertNotIn(word, log)


if __name__ == "__main__":
    unittest.main()
