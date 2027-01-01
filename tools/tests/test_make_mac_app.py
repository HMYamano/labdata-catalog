"""Mac版を作る道具の試験（決定022）。Python本体と、Macでしか動かない道具（clangなど）は、作り物に差し替える。"""

import os
import plistlib
import shutil
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import make_kit  # noqa: E402
import make_mac_app  # noqa: E402


class MakeMacAppTest(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / "generated" / f"_unittest-{os.getpid()}-mac"
        self.python = self.dir / "python"
        for name in ("bin/python3.14", "lib/libpython3.14.dylib", "lib/python3.14/LICENSE.txt", "lib/python3.14/os.py",
                     "lib/python3.14/site-packages/勝手に入れた部品.py", "lib/python3.14/test/x.py", "include/x.h"):
            (self.python / name).parent.mkdir(parents=True, exist_ok=True)
            (self.python / name).write_text("x", encoding="utf-8")
        self.addCleanup(shutil.rmtree, self.dir)
        site = Path(sys.modules["make_kit"].__file__).parent.parent / ".venv"
        self.site = next(p for p in (site / "Lib" / "site-packages", *site.glob("lib/python*/site-packages")) if p.is_dir())

    def test_C5_app_has_only_what_is_needed(self):
        ran = []
        with mock.patch.object(make_mac_app, "run", lambda *a: ran.append(a)):
            app = make_mac_app.make(self.python, self.site, self.dir / "out")
        inside = app / "Contents"
        for name in ("Resources/app/desktop.py", "Resources/scanner/labdata_scan.py", "Resources/docs/manual.md", "Resources/licenses/一覧.md",
                     "Resources/python/lib/libpython3.14.dylib", "Resources/python/lib/python3.14/site-packages/django/__init__.py",
                     "Resources/LICENSE", "Resources/NOTICE", "Resources/ja.lproj/InfoPlist.strings", "Resources/labdata.icns"):
            self.assertTrue((inside / name).is_file(), name)
        names = [p.relative_to(app).as_posix() for p in app.rglob("*")]
        for part in ("app/e2e", "app/catalog/tests", "__pycache__", "secret_key", ".sqlite3", "勝手に入れた部品", "python3.14/test", "include/x.h"):
            self.assertEqual([n for n in names if part in n and "site-packages/django" not in n], [], part)
        info = plistlib.loads((inside / "Info.plist").read_bytes())
        self.assertEqual(info["CFBundleShortVersionString"], make_kit.app_version().split("-")[0])
        self.assertIn("読む", info["NSRemovableVolumesUsageDescription"])
        # 起動の部品を作り、最後に全体へ印（署名）を付ける
        self.assertEqual([a[0] for a in ran], ["clang", "codesign", "codesign"])
        with self.assertRaises(SystemExit):  # 前に作ったものを上書きしない
            make_mac_app.make(self.python, self.site, self.dir / "out")

    def test_C5_icon_keeps_the_same_pictures(self):
        data = make_mac_app.icns((ROOT / "packaging" / "icon.ico").read_bytes())
        self.assertEqual(data[:4], b"icns")
        self.assertEqual(struct.unpack(">I", data[4:8])[0], len(data))
        at, kinds = 8, []
        while at < len(data):
            size = struct.unpack(">I", data[at + 4:at + 8])[0]
            kinds.append(data[at:at + 4])
            self.assertEqual(data[at + 8:at + 12], b"\x89PNG")
            at += size
        self.assertIn(b"ic08", kinds)  # 256×256

    def test_C5_start_keeps_data_away_from_the_app(self):
        text = make_mac_app.LAUNCHER.read_text(encoding="utf-8")
        self.assertIn("Library/Application Support/labdata", text)


if __name__ == "__main__":
    unittest.main()
