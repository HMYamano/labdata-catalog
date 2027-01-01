"""小型スキャナーの試験（T03、決定012）。データはすべて架空。"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scanner"), str(ROOT / "tools"), str(ROOT / "app")]

import labdata_scan as ls  # noqa: E402
from e2e import longpath  # noqa: E402


class ScannerTest(unittest.TestCase):
    def setUp(self):
        self.base = ROOT / "generated" / f"_unittest-{os.getpid()}-scanner"
        self.src = self.base / "HDDの代わり"
        self.out = self.base / "out"
        os.makedirs(self.src)
        self.addCleanup(lambda: longpath.remove(self.base))

    def make(self, rel, size=3, mtime_ns=1_700_000_000_123_456_700):
        longpath.write(self.src, rel, b"x" * size, mtime_ns)

    def lines(self, path):
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]

    def test_T03_long_paths_are_listed_completely(self):
        deep = "/".join(["とても長いフォルダの名前" * 4] * 9) + "/最後.tif"
        self.make(deep)
        self.make("JO15/ＲＵＮ０３.TIF", 5)
        self.assertGreater(len(str(self.src)) + len(deep), 400)
        r = ls.scan(self.src)
        self.assertEqual(sorted(r.files), sorted([(deep, 3, 1_700_000_000_123), ("JO15/ＲＵＮ０３.TIF", 5, 1_700_000_000_123)]))
        self.assertEqual((r.folders, r.bytes, r.unreadable), (10, 8, []))

    def test_T03_list_file_has_no_absolute_path_and_ends_with_counts(self):
        self.make("a/b.txt")
        path = ls.save(ls.scan(self.src), self.src, self.out)
        rows = self.lines(path)
        self.assertEqual((rows[0]["format"], rows[0]["version"], rows[0]["name"]), ("labdata-list", 1, "HDDの代わり"))
        self.assertEqual(rows[1], ["a/b.txt", 3, 1_700_000_000_123])
        self.assertEqual(rows[-1], {"end": True, "files": 1, "folders": 1, "bytes": 3, "excluded": 0, "links": 0, "unreadable": 0})
        text = path.read_text(encoding="utf-8")
        self.assertNotIn(":\\", text)
        self.assertNotIn(str(self.base.name), text)
        self.assertEqual([p.name for p in self.out.iterdir()], [path.name])  # 書きかけを残さない

    def test_T03_source_is_never_written(self):
        self.make("a/b.txt")
        before = [(d, sorted(ds), sorted(fs), os.stat(d).st_mtime_ns) for d, ds, fs in os.walk(self.src)]
        r = ls.scan(self.src)
        for bad in (self.src, self.src / "a", self.src / "new"):
            with self.assertRaises(ls.ScanError):
                ls.save(r, self.src, bad)
        self.assertEqual(before, [(d, sorted(ds), sorted(fs), os.stat(d).st_mtime_ns) for d, ds, fs in os.walk(self.src)])

    def test_P6_os_files_are_excluded_and_links_are_not_followed(self):
        self.make("a/Thumbs.db")
        self.make("$RECYCLE.BIN/x.txt")
        self.make("a/b.txt")
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.src / "a"), str(self.src / "つなぎ"))
        else:
            os.symlink(self.src / "a", self.src / "つなぎ")
        r = ls.scan(self.src)
        self.assertEqual([f[0] for f in r.files], ["a/b.txt"])
        self.assertEqual((r.excluded, r.links), (2, 1))

    def test_T03_names_read_on_a_mac_are_the_same_as_on_windows(self):
        """Macは「が」を「か」と濁点に分けて返すことがある。そろえないと、同じHDDの再スキャンが「別のHDD」に見える。"""
        split = "か\u3099そう/は\u309aす.tif"
        kept = "神\ufa19/Å\u212b.txt"  # Macが分けない文字は、そのままにする
        for mac, want in ((True, ["がそう/ぱす.tif", kept]), (False, [split, kept])):
            with mock.patch.object(ls, "MAC", mac):
                self.assertEqual([ls.same_name(n) for n in (split, kept)], want)
        self.make("か\u3099そう/は\u309aす.tif")
        with mock.patch.object(ls, "MAC", True):
            self.assertEqual([f[0] for f in ls.scan(self.src).files], ["がそう/ぱす.tif"])

    def test_P6_unreadable_folder_is_reported_and_lost_drive_is_a_failure(self):
        self.make("だめ/b.txt")
        self.make("よい/c.txt")
        real, gone = os.scandir, []

        def scandir(p):
            if str(p).endswith("だめ"):
                gone.append(1)
                raise PermissionError(13, "x")
            if gone and lost:
                raise FileNotFoundError(2, "x")
            return real(p)

        lost = False
        with mock.patch.object(ls.os, "scandir", scandir):
            r = ls.scan(self.src)
        self.assertEqual(r.unreadable, [("だめ", "folder", "NotAllowedError")])
        self.assertEqual([f[0] for f in r.files], ["よい/c.txt"])
        lost, gone[:] = True, []
        with mock.patch.object(ls.os, "scandir", scandir), self.assertRaisesRegex(ls.ScanError, "接続"):
            ls.scan(self.src)

    def test_P6_stop(self):
        self.make("a/b.txt")
        with self.assertRaises(ls.Stopped):
            ls.scan(self.src, should_stop=lambda: True)

    def test_P6_window_scans_and_saves_with_one_choice(self):
        self.make("a/b.txt")
        app = ls.App(self.out, ask=lambda: str(self.src))
        self.addCleanup(app.destroy)
        app.withdraw()
        app.choose()
        for _ in range(500):
            app.update()
            if app.saved:
                break
            app.after(10)
        self.assertTrue(app.saved.exists())
        self.assertIn("1件", app.message.get())
        self.assertIn("登録", app.message.get())

    def test_P6_window_grows_so_that_nothing_is_cut_off(self):
        app = ls.App(self.out)
        self.addCleanup(app.destroy)
        app.geometry("+-4000+0")  # 画面の外に出して確かめる
        app.message.set("長い案内\n" * 40)
        for _ in range(10):
            app.update()
            app.after(10)
        # 画面より大きい窓は、Windowsが画面に収まる大きさまでに抑える（小さい画面では、ここで決まる）
        self.assertGreaterEqual(app.winfo_height(), min(app.winfo_reqheight(), app.maxsize()[1]))
        self.assertGreater(app.winfo_height(), app.minsize()[1])
        self.assertGreaterEqual(app.winfo_width(), app.winfo_reqwidth())

    def test_T13_scanner_has_no_network_code(self):
        text = (ROOT / "scanner" / "labdata_scan.py").read_text(encoding="utf-8")
        for word in ("socket", "urllib", "http", "requests"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
