"""デスクトップアプリの通し試験（T03、T13、決定013）。本物のサーバーと、画面を出さないEdgeで動かす。

実行（リポジトリの最上位で）: uv run --locked python -B -m unittest discover -s app -p "test_edge*.py" -t app
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter
import unittest
from pathlib import Path
from unittest import mock

import desktop

from . import longpath
from .edge import EDGE, Edge
from .server import APP, GENERATED

PASSWORD = "tanuki-no-kasa-88"


@unittest.skipUnless(EDGE, "Edge がないため飛ばす")
class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.dir = GENERATED / f"_unittest-{os.getpid()}-desktop"
        self.src = self.dir / "ひみつの起点"
        self.deep = "/".join(["とても長いフォルダの名前" * 4] * 9) + "/深いところ.tif"
        for rel in (self.deep, "JO15/run03.TIF"):
            longpath.write(self.src, rel)
        self.addCleanup(lambda: Edge.wait_for(self.removed, "一時フォルダの片付け", 15))

    def removed(self):
        longpath.remove(self.dir, ignore_errors=True)
        return not self.dir.exists()

    def test_T03_choose_read_check_and_register_in_one_window(self):
        env = {**os.environ, "LABDATA_DATA_DIR": str(self.dir / "data"), "PYTHONUTF8": "1"}
        with open(self.dir / "log.txt", "w", encoding="utf-8") as log:
            p = subprocess.Popen([sys.executable, "-B", str(APP / "e2e" / "desktop_runner.py"), str(self.src), PASSWORD],
                                 env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait, 15)
        self.addCleanup(p.stdin.close)
        opening = p.stdout.readline().strip()
        url = opening.split("/open?")[0]
        self.assertTrue(url.startswith("http://127.0.0.1:"), (self.dir / "log.txt").read_text(encoding="utf-8")[-1500:])
        e = Edge(self.dir / "profile")
        self.addCleanup(e.close)
        e.go(opening)
        e.fill("[name=username]", "ope")
        e.fill("[name=password]", PASSWORD)
        e.submit("main button")
        e.go(url + "/hdds/new")
        e.fill("[name=name]", "窓の確認")
        e.submit("main button")
        code = e.text(".label").strip()
        e.submit("main a[href$='/scan']")
        e.fill("#tail", code[-4:])
        folder = os.environ.get("LABDATA_SHOTS")
        if folder:
            e.screenshot(Path(folder) / "desktop-scan.png")
        e.events.clear()
        e.click("#local")
        e.wait("!document.getElementById('step-confirm').hidden")
        self.assertIn("2件", e.text("#summary"))
        e.click("#send")
        e.wait("!document.getElementById('step-done').hidden")
        sent = json.dumps([r.get("postData", "") for r in e.requests()], ensure_ascii=False)
        for word in ("ひみつの起点", str(APP.parent)[:9]):
            self.assertNotIn(word, sent)
        self.assertTrue(all(r["url"].startswith((url, "blob:")) for r in e.requests()))
        e.go(url + "/")
        e.fill("#q", "深いところ")
        e.click("#search button")
        e.wait("document.getElementById('status').textContent.includes('件')")
        self.assertIn(self.deep, e.js("return [...document.querySelectorAll('#results .path')].map((x) => x.firstChild.textContent)"))
        self.assertEqual(e.problems(), [])


class WindowTest(unittest.TestCase):
    def test_P6_folder_window_opens_in_the_main_thread(self):
        root = tkinter.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        threads, got = [], []
        picker = desktop.Picker(root, lambda: threads.append(threading.current_thread()) or "選んだ場所")
        t = threading.Thread(target=lambda: got.append(picker()))
        t.start()
        end = time.monotonic() + 5
        while t.is_alive() and time.monotonic() < end:
            root.update()
            time.sleep(0.01)
        self.assertEqual((threads, got), ([threading.main_thread()], ["選んだ場所"]))

    def test_P1_second_start_is_refused(self):
        path = GENERATED / f"_unittest-{os.getpid()}.lock"
        self.addCleanup(path.unlink)
        first = desktop.lock(path)
        self.assertIsNotNone(first)
        self.assertIsNone(desktop.lock(path))
        first.close()
        again = desktop.lock(path)
        self.assertIsNotNone(again)
        again.close()

    def test_C5_mac_panel_opens_again_and_quits(self):
        """Macは窓を閉じてもブラウザが終わらないため、小さな窓で開き直しと終了を行う（決定022）。"""
        root = tkinter.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        calls = []
        panel = desktop.Panel(root, lambda: calls.append("open"), lambda: calls.append("quit"))
        panel.again.invoke()
        panel.end.invoke()
        root.tk.call(root.protocol("WM_DELETE_WINDOW"))  # 窓の閉じるボタン
        self.assertEqual(calls, ["open", "quit", "quit"])
        root.attributes("-topmost", True)
        panel.show()  # Dockのアイコンを押したとき。画面は増やさず、小さな窓を出すだけ
        self.assertEqual((root.state(), root.attributes("-topmost"), len(calls)), ("normal", 0, 3))

    def test_C5_browser_is_started_again_only_when_it_is_gone(self):
        first, later = mock.Mock(), mock.Mock()
        first.poll.return_value = None
        opened = [first, later]
        browser = desktop.Browser(lambda: opened.pop(0))
        browser.open()
        browser.open()  # 動いているブラウザが、新しい窓を受け持つ
        browser.close()
        first.terminate.assert_called_once()
        later.terminate.assert_not_called()
        self.assertEqual(opened, [])

    def test_T19_restarted_edge_is_not_taken_as_a_closed_window(self):
        """インストーラーから開くと、Edgeは自分を起動し直し、最初のプロセスがすぐ終わる。窓が残っていれば、アプリを終わらせない。"""
        folder = GENERATED / f"_unittest-{os.getpid()}-window"
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder)
        process, clock = mock.Mock(), [0.0]
        process.poll.return_value = None
        with mock.patch.object(desktop.time, "monotonic", lambda: clock[0]):
            closed = desktop.close_watcher(process, folder)
            self.assertFalse(closed())
            process.poll.return_value = 0  # 起動し直しの間は、どちらのEdgeもいない
            self.assertFalse(closed())
            (folder / "lockfile").touch()  # 起動し直したEdgeが、窓を開いている
            clock[0] = 60.0
            self.assertFalse(closed())
            (folder / "lockfile").unlink()  # 利用者が窓を閉じた
            self.assertFalse(closed())
            clock[0] = 60.0 + desktop.CLOSE_SECONDS
            self.assertTrue(closed())

    def test_T19_installer_mark_is_not_passed_to_edge(self):
        with mock.patch.dict(os.environ, {"__COMPAT_LAYER": "Installer"}), mock.patch.object(desktop.subprocess, "Popen") as popen:
            desktop.open_window(Path("edge"), "about:blank", Path("profile"))
        self.assertNotIn("__COMPAT_LAYER", popen.call_args.kwargs["env"])


if __name__ == "__main__":
    unittest.main()
